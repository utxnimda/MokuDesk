"""Local, explicit image catalog maintenance. No scans, network or writes by default."""
from pathlib import Path
import argparse
from hashlib import sha256
import json
import sys

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP / "apps/framework/backend"))
from work_catalog_yaml.desktop import SingleInstance, configure_desktop_workspace  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", required=True, type=Path)
    tasks = parser.add_subparsers(dest="action", required=True)
    tasks.add_parser("info")
    migrate = tasks.add_parser("migrate")
    migrate.add_argument("--revision", required=True)
    migrate.add_argument("--backup", required=True, type=Path)
    index = tasks.add_parser("index")
    index.add_argument("--revision", required=True)
    index.add_argument("--album-id", required=True)
    index.add_argument("--variant-id", required=True)
    args = parser.parse_args()
    directory = args.workspace
    if (not directory.is_absolute() or not (directory / "config").is_dir()
            or not (directory / "data").is_dir() or directory.resolve().is_relative_to(APP)):
        parser.error("请指定源码之外的独立作品数据工作区绝对路径")
    configure_desktop_workspace(APP, directory)
    from image_manager import fingerprints, service
    from work_catalog_yaml.persistence import directory_write_transaction

    def summary(state):
        print(json.dumps({"revision": state["revision"], "albums": len(state["albums"]),
                          "versions": sum(len(a["variants"]) for a in state["albums"])}))

    if args.action == "info":
        summary(service.list_albums({}))
        return
    lock = SingleInstance()
    if not lock.acquire():
        parser.error("作品管理器正在使用工作区，请等待其释放")
    try:
        if args.action == "migrate":
            path = service._path()
            backup = args.backup
            if (not backup.is_absolute() or backup.resolve().is_relative_to(directory.resolve())
                    or backup.resolve().is_relative_to(APP) or backup.exists()):
                parser.error("请指定工作区和程序目录之外的新备份文件绝对路径")
            with directory_write_transaction(path.parent):
                previous = service._marker(path)
                if not previous or sha256(previous).hexdigest() != args.revision or service._manifest(previous)[0] is not None:
                    parser.error("不是指定修订的 v1 数据库")
                with backup.open("xb") as stream:
                    stream.write(previous)
                if backup.read_bytes() != previous:
                    raise OSError("图集备份不一致")
                summary(service.migrate_to_yaml(args.revision))
        else:
            print(json.dumps(fingerprints.index_version(args.album_id, args.variant_id, args.revision)))
    except (ValueError, OSError, RuntimeError) as exc:
        parser.error(str(exc))
    finally:
        lock.release()


if __name__ == "__main__":
    main()
