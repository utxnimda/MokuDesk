"""Read image metadata offline and export a review file outside the media directory."""
from pathlib import Path
import argparse
import json
import sys

FEATURE = Path(__file__).resolve().parents[1] / "apps" / "features" / "image-manager"
sys.path.insert(0, str(FEATURE / "backend"))

from image_manager.inventory import inventory  # noqa: E402


def main():
    # Redirected Windows streams can default to a legacy code page. Keep
    # Chinese messages and paths printable even after the report is saved.
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace")
    parser = argparse.ArgumentParser(description="只读盘点图集，不联网、不入库、不执行快捷方式")
    parser.add_argument("--root", type=Path, required=True, help="图集根目录的绝对路径")
    parser.add_argument("--ledger", type=Path, help="可选的旧 yande.re 台账")
    parser.add_argument("--output", type=Path, required=True, help="图集目录外的新 JSON 文件")
    parser.add_argument("--no-dimensions", action="store_true", help="跳过图片头和尺寸检查")
    args = parser.parse_args()
    try:
        target = args.output.resolve()
        if target.is_relative_to(args.root.resolve()) or target.suffix.lower() != ".json":
            parser.error("请将 JSON 保存到图集根目录之外")
        if target.exists() or args.output.is_symlink():
            parser.error("输出路径已存在，请换用新文件名")
        data = inventory(args.root, args.ledger, dimensions=not args.no_dimensions)
        with target.open("x", encoding="utf-8") as report:
            json.dump(data, report, ensure_ascii=False, separators=(",", ":"))
        print(json.dumps(data["summary"], ensure_ascii=False))
        print(f"待核对 {len(data['issues'])} 个文件或目录问题，详情见 {target}")
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
