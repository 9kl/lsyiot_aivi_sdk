"""Create a GB snapshot and save verified images to a chosen directory."""

import argparse
import uuid
from pathlib import Path

from lsyiot_aivi_sdk import AiviClient


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("channel_id", type=int)
    parser.add_argument("--output", type=Path, default=Path("snapshots"))
    args = parser.parse_args()
    with AiviClient() as client:
        job = client.snapshots.create(args.channel_id, request_key=uuid.uuid4().hex)
        result = client.snapshots.wait(job["snapshot_id"])
        print(result["state"], result["message"])
        args.output.mkdir(parents=True, exist_ok=True)
        for item in result["images"]:
            path = args.output / (item["image_id"] + ".jpg")
            with path.open("xb") as output:
                output.write(client.snapshots.image(job["snapshot_id"], item["image_id"]))
            print(path)


if __name__ == "__main__":
    main()
