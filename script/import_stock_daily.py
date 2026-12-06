"""把通达信日线文本导入 VeighNa 的 PostgreSQL dbbardata 表。

只读取文件名以 SZ、SH 开头的文件。SZ 写入交易所 SZSE，SH 写入 SSE。
成交量由股换算成手（除以 100），成交额由元换算成万元（除以 10000），均保留两位小数。
"""

from __future__ import annotations

import argparse
import time
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

import psycopg2
from psycopg2.extras import execute_values


DATA_DIR = Path(r"C:\new_tdx64\T0002\export")
EXCHANGE_MAP = {
    "SZ": "SZSE",
    "SH": "SSE",
}
INTERVAL = "d"

DB_CONFIG = {
    "host": "127.0.0.1",
    "port": 15432,
    "dbname": "vnpy",
    "user": "postgres",
    "password": "goldfreedom",
}

INSERT_SQL = """
INSERT INTO dbbardata (
    symbol, exchange, datetime, "interval",
    volume, turnover, open_interest,
    open_price, high_price, low_price, close_price
) VALUES %s
ON CONFLICT (symbol, exchange, "interval", datetime) DO UPDATE SET
    volume = EXCLUDED.volume,
    turnover = EXCLUDED.turnover,
    open_interest = EXCLUDED.open_interest,
    open_price = EXCLUDED.open_price,
    high_price = EXCLUDED.high_price,
    low_price = EXCLUDED.low_price,
    close_price = EXCLUDED.close_price
"""

OVERVIEW_SQL = """
INSERT INTO dbbaroverview (symbol, exchange, "interval", count, start, "end")
SELECT symbol, exchange, "interval", COUNT(*), MIN(datetime), MAX(datetime)
FROM dbbardata
WHERE symbol = %s AND exchange = %s AND "interval" = %s
GROUP BY symbol, exchange, "interval"
ON CONFLICT (symbol, exchange, "interval") DO UPDATE SET
    count = EXCLUDED.count,
    start = EXCLUDED.start,
    "end" = EXCLUDED."end"
"""


def round_2(value: str, divisor: int) -> float:
    """按指定单位换算后四舍五入到两位小数。"""
    number = (Decimal(value) / Decimal(divisor)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return float(number)


def parse_symbol(path: Path) -> str:
    """从 SZ#000001.txt 这类文件名取出股票代码。"""
    stem = path.stem
    if "#" in stem:
        return stem.split("#", 1)[1]
    return stem[2:]


def parse_file(path: Path) -> list[tuple]:
    """解析一只股票的通达信日线文件。"""
    exchange = EXCHANGE_MAP[path.name[:2]]
    symbol = parse_symbol(path)
    rows: dict[datetime, tuple] = {}

    for line in path.read_text(encoding="gbk").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "日期" in line:
            continue

        parts = line.split()
        if len(parts) < 7 or "/" not in parts[0]:
            continue

        bar_datetime = datetime.strptime(parts[0], "%d/%m/%Y")
        rows[bar_datetime] = (
            symbol,
            exchange,
            bar_datetime,
            INTERVAL,
            round_2(parts[5], 100),
            round_2(parts[6], 10000),
            0,
            float(parts[1]),
            float(parts[2]),
            float(parts[3]),
            float(parts[4]),
        )

    return [rows[key] for key in sorted(rows)]


def list_files(data_dir: Path) -> list[Path]:
    """列出需要导入的 SZ、SH 文件。"""
    files = [
        path for path in data_dir.iterdir()
        if path.is_file() and path.name[:2] in EXCHANGE_MAP
    ]
    return sorted(files, key=lambda path: path.name)


def import_files(files: list[Path]) -> None:
    """把解析结果写入 dbbardata，并同步更新 dbbaroverview。"""
    conn = psycopg2.connect(**DB_CONFIG)
    imported = 0
    skipped = 0
    failed: list[str] = []
    started = time.perf_counter()

    try:
        for index, path in enumerate(files, start=1):
            try:
                bars = parse_file(path)
                if not bars:
                    skipped += 1
                    print(f"[{index}/{len(files)}] 跳过空文件 {path.name}", flush=True)
                    continue

                symbol, exchange = bars[0][0], bars[0][1]
                with conn:
                    with conn.cursor() as cursor:
                        execute_values(cursor, INSERT_SQL, bars, page_size=2000)
                        cursor.execute(OVERVIEW_SQL, (symbol, exchange, INTERVAL))

                imported += len(bars)
                print(
                    f"[{index}/{len(files)}] {path.name} {exchange} {symbol} {len(bars)}条",
                    flush=True,
                )
            except Exception as exc:
                failed.append(f"{path.name}: {exc}")
                print(f"[{index}/{len(files)}] 失败 {path.name}: {exc}", flush=True)
    finally:
        conn.close()

    elapsed = time.perf_counter() - started
    print(
        f"完成: 文件{len(files)} 写入{imported}条 空文件{skipped} 失败{len(failed)} 用时{elapsed:.1f}秒"
    )
    for item in failed:
        print(f"失败明细: {item}")


def main() -> None:
    parser = argparse.ArgumentParser(description="导入通达信 SZ/SH 日线到 vnpy.dbbardata")
    parser.add_argument("--data-dir", type=Path, default=DATA_DIR, help="日线文件目录")
    parser.add_argument("--limit", type=int, default=0, help="只导入前 N 个文件，0 表示全部")
    args = parser.parse_args()

    if not args.data_dir.is_dir():
        raise SystemExit(f"数据目录不存在: {args.data_dir}")

    files = list_files(args.data_dir)
    if args.limit > 0:
        files = files[:args.limit]
    if not files:
        raise SystemExit(f"目录中没有 SZ/SH 文件: {args.data_dir}")

    import_files(files)


if __name__ == "__main__":
    main()
