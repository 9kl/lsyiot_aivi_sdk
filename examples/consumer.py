"""Set AIVI_BASE_URL / AIVI_API_KEY, then: python examples/consumer.py 12."""

import argparse
import time
import uuid

from lsyiot_aivi_sdk import AiviClient


def main():
    parser = argparse.ArgumentParser(description="租流并观察输出代次；不解码或报告运行状态")
    parser.add_argument("channel_id", type=int)
    parser.add_argument("--seconds", type=int, default=30)
    args = parser.parse_args()
    with AiviClient() as client:
        with client.streams.lease(
            args.channel_id, request_key=uuid.uuid4().hex, format="rtsp", consumer_type="other"
        ) as lease:
            claim = lease.wait_ready()
            generation = (claim["resource"]["generation"], claim["output"]["generation"])
            print("视频就绪；请在消费者中读取 output.url", generation)
            deadline = time.monotonic() + args.seconds
            while time.monotonic() < deadline:
                lease.check()
                claim = lease.refresh()
                current = (claim["resource"]["generation"], claim["output"]["generation"])
                if current != generation:
                    print("输出代次变化，消费者应重新连接", current)
                    generation = current
                time.sleep(min(1, max(0, deadline - time.monotonic())))


if __name__ == "__main__":
    main()
