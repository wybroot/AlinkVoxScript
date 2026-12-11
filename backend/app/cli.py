"""Administrative bootstrap. Passwords are never accepted as command arguments."""

import argparse
import asyncio
import getpass
import json
import sys
import warnings
from collections.abc import Sequence

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.db import create_engine
from app.core.errors import AppError, ErrorCode
from app.services.users import SeedAdminResult, seed_admin


def read_password(*, password_stdin: bool) -> str:
    if password_stdin:
        # Bound the read and remove only one terminal line ending, not spaces.
        try:
            value = sys.stdin.read(75).removesuffix("\n").removesuffix("\r")
        except UnicodeError:
            raise AppError(
                ErrorCode.VALIDATION_ERROR, "标准输入必须是有效的 UTF-8 密码"
            ) from None
        if "\n" in value or "\r" in value:
            raise AppError(ErrorCode.VALIDATION_ERROR, "标准输入只能包含一行密码")
        return value
    if not sys.stdin.isatty():
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "无交互终端，请使用 --password-stdin 从标准输入读取密码",
        )
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            password = getpass.getpass("初始管理员密码：")
            confirmation = getpass.getpass("再次输入密码：")
        except getpass.GetPassWarning:
            raise AppError(
                ErrorCode.VALIDATION_ERROR, "终端不支持隐藏密码输入"
            ) from None
    if password != confirmation:
        raise AppError(ErrorCode.VALIDATION_ERROR, "两次输入的密码不一致")
    return password


async def initialize_admin(
    *, username: str, display_name: str, password: str
) -> SeedAdminResult:
    engine = create_engine(get_settings())
    try:
        async with AsyncSession(engine) as session, session.begin():
            return await seed_admin(
                session, username=username, display_name=display_name, password=password
            )
    finally:
        await engine.dispose()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AlinkVoxScript 管理命令")
    commands = parser.add_subparsers(dest="command", required=True)
    seed = commands.add_parser("seed-admin", help="创建初始管理员；不修改已有账号")
    seed.add_argument("--username", required=True)
    seed.add_argument("--display-name", required=True)
    seed.add_argument(
        "--password-stdin", action="store_true", help="从标准输入读取一行密码"
    )
    args = parser.parse_args(argv)
    try:
        password = read_password(password_stdin=args.password_stdin)
        result = asyncio.run(
            initialize_admin(
                username=args.username,
                display_name=args.display_name,
                password=password,
            )
        )
    except AppError as exc:
        print(
            json.dumps(
                {"code": exc.code.value, "message": exc.message}, ensure_ascii=False
            ),
            file=sys.stderr,
        )
        return 1
    except (SQLAlchemyError, OSError, ValueError):
        print("初始化失败；请检查配置、数据库连接与迁移状态。", file=sys.stderr)
        return 1
    except (EOFError, KeyboardInterrupt):
        print("初始化已取消。", file=sys.stderr)
        return 130
    print(
        json.dumps(
            {
                "user_id": str(result.user_id),
                "username": args.username,
                "created": result.created,
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
