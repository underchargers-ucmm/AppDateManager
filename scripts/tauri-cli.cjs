// Older ADM workers export CI=1, but Tauri's boolean CLI option accepts true/false.
if (process.env.CI === "1") process.env.CI = "true";
const {spawnSync} = require("node:child_process");
const {existsSync} = require("node:fs");
const {join} = require("node:path");
const run = (program, args) => {
  const done = spawnSync(program, args, {stdio: "inherit"});
  if (done.status !== 0) process.exit(done.status || 1);
};
run(process.execPath, [require.resolve("@tauri-apps/cli/tauri.js"), ...process.argv.slice(2)]);
const app = join(__dirname, "../src-tauri/target/release/bundle/macos/AppDateManager.app");
// Signed here and not by the updater, so the version that an older ADM installs is signed too.
if (process.platform === "darwin" && process.argv[2] === "build" && existsSync(app)) run("/usr/bin/python3", [join(__dirname, "../worker/adm_sign.py"), app]);
