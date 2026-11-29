// Hook the reviewed EAS CLI's existing pre-publish resolver. It returns the
// original result, and stops the CLI before a group can be created on mismatch.
const fs = require('node:fs');
const path = require('node:path');
const root = path.dirname(path.dirname(fs.realpathSync(process.argv[1])));
const metadata = require(path.join(root, 'package.json'));
if (metadata.name !== 'eas-cli' || metadata.version !== '27.11.0') {
  throw new Error('ADM requires the reviewed EAS CLI 27.11.0 for publishing.');
}
const expected = JSON.parse(process.env.ADM_EXPO_EXPECTED);
const rejection = process.env.ADM_EXPO_REJECTION;
delete process.env.ADM_EXPO_EXPECTED;
delete process.env.ADM_EXPO_REJECTION;
function stop() {
  fs.writeFileSync(rejection, 'runtime-rejected', {flag: 'wx', mode: 0o600});
  throw new Error('EAS resolved a different Android identity or runtime. Publication stopped.');
}
const publish = require(path.join(root, 'build/project/publish.js'));
const original = publish.getRuntimeVersionInfoObjectsAsync;
if (typeof original !== 'function') throw new Error('EAS runtime guard unavailable');
publish.getRuntimeVersionInfoObjectsAsync = async function (options) {
  const { exp, platforms } = options;
  const result = await original(options).catch(stop);
  const info = result[0]?.runtimeVersionInfo;
  if (platforms.length !== 1 || result.length !== 1 || result[0].platform !== 'android' ||
      exp.extra?.eas?.projectId !== expected.project || exp.android?.package !== expected.package ||
      exp.updates?.url !== expected.url || exp.updates?.enabled === false ||
      (exp.android?.runtimeVersion ?? exp.runtimeVersion)?.policy !== 'fingerprint' ||
      info?.runtimeVersion !== expected.runtime || info.expoUpdatesRuntimeFingerprintHash !== expected.runtime ||
      !info.expoUpdatesRuntimeFingerprint?.fingerprintSources?.length) {
    stop();
  }
  return result;
};
