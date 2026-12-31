"""
创建租户及其首个管理员账号(运维命令, 不对外暴露接口)

用法:
    uv run python -m scripts.create_tenant --code acme --name "Acme 公司" --admin admin
"""
import argparse
import asyncio
import getpass

from sqlalchemy import select

from core.db import SessionLocal, engine
from core.security import hash_password
from models import Tenant, User


async def main(code: str, name: str, admin: str, password: str) -> None:
    async with SessionLocal() as db:
        if await db.scalar(select(Tenant).where(Tenant.code == code)):
            raise SystemExit(f"租户编码已存在: {code}")

        tenant = Tenant(code=code, name=name)
        db.add(tenant)
        await db.flush()  # 把 INSERT 发给数据库但不提交, 拿到 tenant.id

        db.add(User(
            tenant_id=tenant.id,
            username=admin,
            password_hash=hash_password(password),
            role="admin",
        ))
        await db.commit()  # 租户和管理员在同一个事务里, 要么都成功要么都失败
        print(f"已创建租户 {code} ({tenant.id}), 管理员: {admin}")
    await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="创建租户及管理员")
    parser.add_argument("--code", required=True, help="租户编码(登录时输入)")
    parser.add_argument("--name", required=True, help="租户名称")
    parser.add_argument("--admin", default="admin", help="管理员用户名")
    args = parser.parse_args()

    # 密码交互输入, 不出现在命令行历史里
    pwd = getpass.getpass("管理员密码: ")
    if len(pwd) < 8:
        raise SystemExit("密码至少 8 位")
    if pwd != getpass.getpass("再次输入: "):
        raise SystemExit("两次密码不一致")

    asyncio.run(main(args.code.strip(), args.name.strip(), args.admin.strip(), pwd))
