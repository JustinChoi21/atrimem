// Has iCloud Drive uploaded these files? (#120) — run by copy-backups.sh:
//
//   osascript -l JavaScript upload-state.js FILE...
//
// Prints one line per FILE, in order: `uploaded`, `waiting` (in iCloud Drive, not uploaded yet) or
// `unknown` (not an iCloud Drive item, or macOS could not say). Reads the file's resource values
// NSURLIsUbiquitousItemKey and NSURLUbiquitousItemIsUploadedKey through the Foundation bridge of
// JavaScript for Automation — part of macOS, no extra tool or Python package. It reads metadata only:
// it never opens a file, so it does not download one that iCloud Drive keeps in the cloud only.
ObjC.import("Foundation");

const UBIQUITOUS = ObjC.unwrap($.NSURLIsUbiquitousItemKey);
const UPLOADED = ObjC.unwrap($.NSURLUbiquitousItemIsUploadedKey);

function stateOf(path) {
  const url = $.NSURL.fileURLWithPath(path);
  const read = url.resourceValuesForKeysError($([UBIQUITOUS, UPLOADED]), null);
  const values = ObjC.deepUnwrap(read) || {};
  if (values[UBIQUITOUS] !== true || typeof values[UPLOADED] !== "boolean") {
    return "unknown";
  }
  return values[UPLOADED] ? "uploaded" : "waiting";
}

function run(argv) {
  return argv.map(stateOf).join("\n");
}
