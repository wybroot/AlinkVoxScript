from unittest.mock import Mock

import pytest

from app.services.storage import provision


def test_limited_storage_account(monkeypatch: pytest.MonkeyPatch) -> None:
    client, admin = Mock(), Mock()
    monkeypatch.setattr(provision, "Minio", Mock(return_value=client))
    monkeypatch.setattr(provision, "MinioAdmin", Mock(return_value=admin))
    monkeypatch.setenv("MINIO_USER", "root")
    monkeypatch.setenv("MINIO_PASSWORD", "r" * 40)
    monkeypatch.setenv("MINIO_APP_USER", "root")
    monkeypatch.setenv("MINIO_APP_PASSWORD", "a" * 40)
    with pytest.raises(ValueError):
        provision.provision()
    admin.user_add.assert_not_called()
    monkeypatch.setenv("MINIO_APP_USER", "runtime")
    client.bucket_exists.side_effect = [False, True]
    provision.provision()
    provision.provision()
    client.make_bucket.assert_called_once_with("voxnote")
    client.delete_bucket_policy.assert_called_with("voxnote")
    admin.user_add.assert_called_with("runtime", "a" * 40)
    admin.policy_set.assert_called_with("voxnote-objects", user="runtime")
    bucket, objects = admin.policy_add.call_args.kwargs["policy"]["Statement"]
    assert bucket["Resource"] == ["arn:aws:s3:::voxnote"]
    assert objects["Resource"] == ["arn:aws:s3:::voxnote/*"]
    assert set(bucket["Action"]) == {
        "s3:GetBucketLocation",
        "s3:ListBucket",
        "s3:ListBucketMultipartUploads",
    }
    assert set(objects["Action"]) == {
        "s3:GetObject",
        "s3:PutObject",
        "s3:DeleteObject",
        "s3:AbortMultipartUpload",
        "s3:ListMultipartUploadParts",
    }
