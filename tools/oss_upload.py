# -*- coding: utf-8 -*-
"""把构建产物同步到阿里云 OSS（盒子直接读这里，秒级生效）。

用法：设置环境变量 OSS_AK / OSS_SK 后运行
    python tools/oss_upload.py
需要：pip install oss2
"""
import os
import sys

try:
    import oss2
except ImportError:
    print("缺少 oss2，请先 pip install oss2")
    sys.exit(1)

AK = os.environ.get("OSS_AK", "")
SK = os.environ.get("OSS_SK", "")
ENDPOINT = "https://oss-cn-beijing.aliyuncs.com"
BUCKET = "whhold"

# 本地文件 -> OSS 对象名
FILES = [
    ("dist/home-data.json", "home-data.json"),
    ("dist/config.lite.json", "config.lite.json"),
    ("dist/config.self.json", "config.self.json"),
    ("dist/config.adult.json", "config.adult.json"),
]


def main():
    if not AK or not SK:
        print("请先设置环境变量 OSS_AK / OSS_SK")
        return 1
    bucket = oss2.Bucket(oss2.Auth(AK, SK), ENDPOINT, BUCKET)
    ok = 0
    for local, remote in FILES:
        if not os.path.exists(local):
            print("跳过（不存在）:", local)
            continue
        try:
            bucket.put_object_from_file(remote, local)
            print("已上传:", remote)
            ok += 1
        except Exception as exc:  # noqa: BLE001
            print("上传失败:", remote, exc)
    print("完成，上传", ok, "个")
    return 0


if __name__ == "__main__":
    sys.exit(main())
