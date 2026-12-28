/** The screens are written for a Mac. In a Windows build the same words name what is there. */
const words = [[/\b([Tt])his Mac\b/g, '$1his PC'], [/\bthe Mac clipboard\b/g, 'the clipboard'], [/\b(?:macOS )?Keychain\b/g, 'Windows key store'],
  [/\bin Finder\b/g, 'in Explorer'], [/ with macOS launchd\b/g, ' after you sign in to Windows'], [/'zsh'/g, "'PowerShell'"], [/\bmacOS\b/g, 'Windows']];
const windowsWords = {name: 'windows-words', enforce: 'pre', transform: (code, id) =>
  /[\\/]src[\\/][^\\/]+\.tsx?$/.test(id.split('?')[0]) ? words.reduce((text, [from, to]) => text.replace(from, to), code) : null};

export default {plugins: process.env.TAURI_ENV_PLATFORM === 'windows' ? [windowsWords] : []};  // Tauri names the system it builds for.
