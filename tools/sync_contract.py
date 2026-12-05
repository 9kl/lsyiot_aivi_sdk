"""Export the current public contract without platform configuration or credentials."""

import argparse
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
METHODS = {
    "listChannels": "channels.list",
    "acquireLease": "streams.acquire",
    "getLease": "streams.get",
    "renewLease": "streams.renew",
    "releaseLease": "streams.release",
    "controlPlayback": "streams.control_playback",
    "queryRecords": "records.query",
    "controlPtz": "ptz.control",
    "queryPresets": "presets.query",
    "controlPreset": "presets.control",
    "queryDeviceHealth": "device_health.query",
    "getDeviceCapabilities": "device_health.detail",
    "applyHomePosition": "home_position.apply",
    "queryEvents": "events.query",
    "createSnapshot": "snapshots.create",
    "listSnapshots": "snapshots.query",
    "getSnapshot": "snapshots.get",
    "getSnapshotImage": "snapshots.image",
    "getOpenApi": "openapi",
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--platform", type=Path, required=True)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    platform = args.platform.resolve(strict=True)
    python = platform / ".venv" / "Scripts" / "python.exe"
    if not python.exists():
        python = platform / ".venv" / "bin" / "python"
    result = subprocess.run(
        [
            str(python),
            "-c",
            "import json; from lsy_video_intelligence.web.openapi import document; print(json.dumps(document()))",
        ],
        cwd=platform,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf8",
    )
    contract = json.loads(result.stdout)
    # API guide and example inventory are not part of the SDK's published metadata.
    contract["info"].pop("description", None)
    source = json.dumps(contract, ensure_ascii=False, indent=2)
    source = re.sub(r"\b\d{20}\b", "34020000001320000001", source) + "\n"
    rows = [
        "# API 清单",
        "",
        "正常 JSON 方法返回 `data`；下载图片返回 `bytes`，`openapi()` 返回完整标准文档。",
        "",
        "| SDK 方法（`client.`） | HTTP | 路径 | 权限 |",
        "| --- | --- | --- | --- |",
    ]
    operations = {}
    for path, verbs in contract["paths"].items():
        for verb, operation in verbs.items():
            name = operation["operationId"]
            operations[name] = (path, verb, operation)
    if set(operations) != set(METHODS):
        raise SystemExit("平台接口与 SDK 映射不一致，请先补齐方法")
    for name, method in METHODS.items():
        path, verb, operation = operations[name]
        scope = operation["description"].split("。", 1)[0].replace("所需权限：", "")
        rows.append(f"| `{method}()` | {verb.upper()} | `{path}` | {scope} |")
    readme = ROOT / "README.md"
    start, end = "<!-- api:routes:start -->", "<!-- api:routes:end -->"
    before, section = readme.read_text(encoding="utf8").split(start, 1)
    _, after = section.split(end, 1)
    readme_text = before + start + "\n" + "\n".join(rows[4:]) + "\n" + end + after
    outputs = {
        ROOT / "tests/fixtures/openapi.json": source,
        ROOT / "docs/api.md": "\n".join(rows) + "\n",
        readme: readme_text,
    }
    for path, content in outputs.items():
        if args.check:
            if not path.exists() or path.read_text(encoding="utf8") != content:
                raise SystemExit(f"接口契约需要更新：{path.name}")
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf8")
    print(f"{'Checked' if args.check else 'Exported'} {len(operations)} public API operations")


if __name__ == "__main__":
    main()
