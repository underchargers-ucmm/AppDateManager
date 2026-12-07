"""Bounded read-only bridge to a locally selected Appium 4 native Android session."""
import hashlib
import json
import re
import time
import urllib.request
import xml.etree.ElementTree as ET

MAX_RESPONSE = 2 * 1024 * 1024
MAX_NODES = 250
SESSION_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
BOUNDS = re.compile(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError("Appium redirects are not permitted")


def get(session_id, endpoint):
    if not isinstance(session_id, str) or not SESSION_ID.fullmatch(session_id):
        raise ValueError("Select an exact local Appium session ID")
    if endpoint not in ("appium/capabilities", "appium/device/current_package", "source"):
        raise ValueError("Unsupported Appium endpoint")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    url = "http://127.0.0.1:4723/session/" + session_id + "/" + endpoint
    try:
        with opener.open(url, timeout=8) as response:
            raw = response.read(MAX_RESPONSE + 1)
        if len(raw) > MAX_RESPONSE:
            raise ValueError("Appium response exceeded the limit")
        return json.loads(raw)["value"]
    except (OSError, KeyError, TypeError, UnicodeError, json.JSONDecodeError):
        raise ValueError("Local Appium session unavailable; reconnect in Inspector") from None


def verify(session_id, serial, package):
    response = get(session_id, "appium/capabilities")
    # Appium 4 returns value.capabilities, not capabilities directly.
    caps = response.get("capabilities") if isinstance(response, dict) else None
    if not isinstance(caps, dict):
        raise ValueError("Invalid Appium capabilities")

    def cap(key):
        plain, prefixed = caps.get(key), caps.get("appium:" + key)
        if plain is not None and prefixed is not None and plain != prefixed:
            raise ValueError("Conflicting Appium capabilities")
        return plain if plain is not None else prefixed

    if (cap("udid") != serial or cap("appPackage") != package
            or str(cap("automationName")).lower() != "uiautomator2"
            or str(cap("platformName")).lower() != "android"
            or cap("noReset") is not True or cap("fullReset") is True
            or get(session_id, "appium/device/current_package") != package):
        raise ValueError("Appium session must match the locally approved device and app")


def parse_nodes(xml, package):
    if (not isinstance(xml, str) or len(xml.encode("utf-8")) > MAX_RESPONSE
            or re.search(r"<!\s*(DOCTYPE|ENTITY)", xml, re.I)):
        raise ValueError("Invalid Appium hierarchy")
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        raise ValueError("Invalid Appium hierarchy") from None
    nodes = []
    for node in root.iter():
        a = node.attrib
        if a.get("package") != package or a.get("displayed") == "false":
            continue
        m = BOUNDS.fullmatch(a.get("bounds", ""))
        if not m or any(len(v) > 5 for v in m.groups()):
            continue
        x1, y1, x2, y2 = map(int, m.groups())
        if not (0 <= x1 < x2 <= 8192 and 0 <= y1 < y2 <= 8192):
            continue
        cls = a.get("class", "")[:160]
        editable = (a.get("password") == "true" or a.get("editable") == "true"
                    or "edittext" in cls.lower())
        nodes.append({
            "index": len(nodes), "class": cls,
            "resource_id": a.get("resource-id", "")[:200],
            "text": "" if editable else a.get("text", "")[:200],
            "description": "" if editable else a.get("content-desc", "")[:200],
            "bounds": [x1, y1, x2, y2], "enabled": a.get("enabled") == "true",
            "clickable": a.get("clickable") == "true",
        })
        if len(nodes) > MAX_NODES:
            raise ValueError("Appium hierarchy exceeds node limit; reduce screen complexity")
    digest = hashlib.sha256(json.dumps(nodes, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return {"nodes": nodes, "hierarchy_sha256": digest}


def hierarchy(session_id, serial, package):
    start = time.monotonic()
    verify(session_id, serial, package)
    xml = get(session_id, "source")
    verify(session_id, serial, package)
    result = parse_nodes(xml, package)
    result["inspection_ms"] = round((time.monotonic() - start) * 1000)
    return result


def tap_point(result, index, digest):
    if result["hierarchy_sha256"] != digest:
        raise ValueError("Hierarchy changed; inspect again before interacting")
    if type(index) is not int or not 0 <= index < len(result["nodes"]):
        raise ValueError("Invalid element index")
    node = result["nodes"][index]
    if not node["clickable"] or not node["enabled"]:
        raise ValueError("Select an enabled clickable element")
    x1, y1, x2, y2 = node["bounds"]
    return (x1 + x2) // 2, (y1 + y2) // 2
