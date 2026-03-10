#!/usr/bin/env python3
"""
将 Python 文件推送到 Android 设备上的 Chaquopy Flask 服务器并立即执行。

用法:
    python tools/push_run.py script.py                   # 默认 127.0.0.1:8090
    python tools/push_run.py script.py --host 192.168.1.5
    python tools/push_run.py script.py --save             # 同时保存到设备

先决条件 (二选一):
    1. adb 端口转发:  adb forward tcp:8090 tcp:8090   → 然后用默认 127.0.0.1
    2. 同一局域网:    直接指定设备 IP (--host)

返回值:
    0  成功      1  执行出错      2  连接/参数错误
"""

import argparse
import json
import sys
import os

try:
    import requests
except ImportError:
    # 如果没装 requests，用 urllib 作为后备
    requests = None

def _post_urllib(url, payload):
    import urllib.request, urllib.error
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        print(f"HTTP {e.code}: {body}", file=sys.stderr)
        sys.exit(2)
    except urllib.error.URLError as e:
        print(f"连接失败: {e.reason}", file=sys.stderr)
        print("提示: 确认 Flask 服务器已启动，或使用 adb forward tcp:8090 tcp:8090", file=sys.stderr)
        sys.exit(2)

def _post_requests(url, payload):
    try:
        resp = requests.post(url, json=payload, timeout=120)
        resp.raise_for_status()
        return resp.json()
    except requests.ConnectionError:
        print("连接失败，确认 Flask 服务器已启动", file=sys.stderr)
        sys.exit(2)
    except requests.HTTPError as e:
        print(f"HTTP 错误: {e}", file=sys.stderr)
        sys.exit(2)

def main():
    parser = argparse.ArgumentParser(description="推送 Python 文件到 Chaquopy 设备执行")
    parser.add_argument("file", help="要执行的 .py 文件路径")
    parser.add_argument("--host", default="127.0.0.1", help="设备 IP (默认 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8090, help="Flask 端口 (默认 8090)")
    parser.add_argument("--save", action="store_true", help="同时将脚本保存到设备")
    args = parser.parse_args()

    if not os.path.isfile(args.file):
        print(f"文件不存在: {args.file}", file=sys.stderr)
        sys.exit(2)

    with open(args.file, "r", encoding="utf-8") as f:
        code = f.read()

    base_url = f"http://{args.host}:{args.port}"
    url = f"{base_url}/dev/exec"
    payload = {"code": code}
    if args.save:
        payload["filename"] = os.path.basename(args.file)

    filename = os.path.basename(args.file)
    print(f"📤 推送 {filename} → {base_url}")
    print(f"{'─' * 50}")

    post_fn = _post_requests if requests else _post_urllib
    result = post_fn(url, payload)

    # 显示结果
    if result.get("stdout"):
        print(result["stdout"], end="")
    if result.get("stderr"):
        print(f"\n[stderr]\n{result['stderr']}", end="", file=sys.stderr)
    if result.get("error"):
        print(f"\n[ERROR]\n{result['error']}", file=sys.stderr)

    elapsed = result.get("elapsed_s", "?")
    images = result.get("images", [])

    print(f"{'─' * 50}")
    status = "✅ 成功" if result.get("ok") else "❌ 出错"
    print(f"{status}  耗时 {elapsed}s", end="")
    if images:
        print(f"  生成 {len(images)} 张图片")
        # 保存图片到本地
        for i, b64 in enumerate(images):
            import base64
            img_name = f"{os.path.splitext(filename)[0]}_output_{i}.png"
            with open(img_name, "wb") as fp:
                fp.write(base64.b64decode(b64))
            print(f"  💾 已保存: {img_name}")
    else:
        print()

    sys.exit(0 if result.get("ok") else 1)


if __name__ == "__main__":
    main()
