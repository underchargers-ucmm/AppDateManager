// Older ADM workers export CI=1, but Tauri's boolean CLI option accepts true/false.
if (process.env.CI === "1") process.env.CI = "true";
require("@tauri-apps/cli/tauri.js");
