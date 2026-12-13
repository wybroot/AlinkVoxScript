"""One-off production bootstrap. Root credentials stay out of application services."""

import os
import sys

from minio import Minio, MinioAdmin
from minio.credentials.providers import StaticProvider

BUCKET = "voxnote"
POLICY = "voxnote-objects"


def provision() -> None:
    root, secret = os.environ["MINIO_USER"], os.environ["MINIO_PASSWORD"]
    user, password = os.environ["MINIO_APP_USER"], os.environ["MINIO_APP_PASSWORD"]
    if not user or user == root or password == secret or len(password) < 32:
        raise ValueError("separate application credentials required")
    credentials = StaticProvider(root, secret)
    client = Minio("minio:9000", credentials=credentials, secure=False)
    if not client.bucket_exists(BUCKET):
        client.make_bucket(BUCKET)
    client.delete_bucket_policy(BUCKET)
    admin = MinioAdmin(endpoint="minio:9000", credentials=credentials, secure=False)
    arn = f"arn:aws:s3:::{BUCKET}"
    admin.policy_add(
        POLICY,
        policy={
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Effect": "Allow",
                    "Action": [
                        "s3:GetBucketLocation",
                        "s3:ListBucket",
                        "s3:ListBucketMultipartUploads",
                    ],
                    "Resource": [arn],
                },
                {
                    "Effect": "Allow",
                    "Action": [
                        "s3:GetObject",
                        "s3:PutObject",
                        "s3:DeleteObject",
                        "s3:AbortMultipartUpload",
                        "s3:ListMultipartUploadParts",
                    ],
                    "Resource": [f"{arn}/*"],
                },
            ],
        },
    )
    admin.user_add(user, password)
    admin.policy_set(POLICY, user=user)


if __name__ == "__main__":
    try:
        provision()
    except Exception as exc:
        print(f"存储权限初始化失败：{type(exc).__name__}", file=sys.stderr)
        sys.exit(1)
