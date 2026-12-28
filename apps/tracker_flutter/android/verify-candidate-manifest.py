"""Check the manifest packaged by the Android release build."""

import sys
from pathlib import Path
from xml.etree import ElementTree

ANDROID = "{http://schemas.android.com/apk/res/android}"
HOST = sys.argv[1]
manifests = Path("build/app/intermediates/packaged_manifests/release").rglob("AndroidManifest.xml")
manifest_path, = manifests
manifest = ElementTree.parse(manifest_path).getroot()
package = manifest.attrib["package"]
permissions = {
    permission.attrib[ANDROID + "name"]
    for permission in manifest
    if permission.tag.startswith("uses-permission")
}

assert package == "org.thehumanrecord.tracker_flutter", package
assert "android.permission.INTERNET" in permissions, permissions
assert permissions <= {
    "android.permission.INTERNET",
    package + ".DYNAMIC_RECEIVER_NOT_EXPORTED_PERMISSION",
}, permissions

application = manifest.find("application")
assert application is not None
assert application.get(ANDROID + "allowBackup") == "false"
assert application.get(ANDROID + "usesCleartextTraffic") == "false"
assert application.get(ANDROID + "debuggable", "false") == "false"
app_links = [
    (activity, link)
    for activity in application.findall("activity")
    for link in activity.findall("intent-filter")
    if any(action.get(ANDROID + "name") == "android.intent.action.VIEW"
           for action in link.findall("action"))
]
(activity, link), = app_links
assert activity.get(ANDROID + "name") == package + ".MainActivity"
assert activity.get(ANDROID + "exported") == "true"
assert link.get(ANDROID + "autoVerify") == "true"
assert {category.get(ANDROID + "name") for category in link.findall("category")} == {
    "android.intent.category.DEFAULT",
    "android.intent.category.BROWSABLE",
}
assert [data.attrib for data in link.findall("data")] == [
    {ANDROID + "scheme": "http"},
    {ANDROID + "scheme": "https"},
    {ANDROID + "host": HOST, ANDROID + "pathPrefix": "/records/"},
]
print("Android candidate manifest verified.")
