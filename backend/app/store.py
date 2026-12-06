"""Durable module records; a write transaction holds its snapshot through validation."""

from contextlib import closing, contextmanager
from contextvars import ContextVar
import json
import os
from pathlib import Path
import sqlite3

from app.seed import SEED_ROWS

# 内部台账：不进入 18 个业务模块的通用资源路由与运营概览计数，
# 仅由专属领域服务（如演练支出执行回执）读写。
INTERNAL_MODULES = {"drill_settlement"}


class Store:
    def __init__(self):
        self.path = Path(os.environ.get("WORKBENCH_DB", "runtime/workbench.sqlite3"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.active = ContextVar("workbench_transaction", default=None)
        with closing(self.connect()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS modules (name TEXT PRIMARY KEY, records TEXT NOT NULL)"
            )
            db.executemany(
                "INSERT OR IGNORE INTO modules VALUES (?,?)",
                [
                    (name, json.dumps(rows, ensure_ascii=False))
                    for name, rows in SEED_ROWS.items()
                ],
            )

    def connect(self):
        return sqlite3.connect(self.path, timeout=10)

    @contextmanager
    def edit(self, module):
        """打开模块的写事务，支持同一事务内跨模块一致提交。

        事务上下文中缓存所有被访问模块的记录快照（snapshot）：
        - 主模块在进入时预载；
        - 事务内首次 rows(其他模块) 时载入并缓存，后续访问返回同一列表；
        - 退出时把所有缓存模块一次性 UPDATE 回库，要么全提交、要么全回滚。

        内部台账（如 drill_settlement）首次写入时模块行尚不存在，
        这里负责补建空记录，避免内部数据被静默丢弃。
        """
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute(
                "SELECT 1 FROM modules WHERE name=?", (module,)
            ).fetchone()
            if existing is None:
                db.execute(
                    "INSERT INTO modules VALUES (?,?)",
                    (module, json.dumps([], ensure_ascii=False)),
                )
            snapshot: dict[str, list] = {module: self.read(db, module)}
            token = self.active.set((db, module, snapshot))
            try:
                yield
                for name, records in snapshot.items():
                    db.execute(
                        "UPDATE modules SET records=? WHERE name=?",
                        (json.dumps(records, ensure_ascii=False), name),
                    )
            finally:
                self.active.reset(token)

    @staticmethod
    def read(db, module):
        row = db.execute(
            "SELECT records FROM modules WHERE name=?", (module,)
        ).fetchone()
        return json.loads(row[0]) if row else []

    def module_names(self):
        return sorted(SEED_ROWS)

    def rows(self, module):
        active = self.active.get()
        if active:
            db, _current, snapshot = active
            if module not in snapshot:
                snapshot[module] = self.read(db, module)
            return snapshot[module]
        with closing(self.connect()) as db:
            return self.read(db, module)

    def find(self, module, entry_id):
        return next((row for row in self.rows(module) if row["id"] == entry_id), None)

    def overview(self):
        with closing(self.connect()) as db:
            modules = []
            for key, encoded in db.execute(
                "SELECT name, records FROM modules ORDER BY name"
            ):
                if key in INTERNAL_MODULES:
                    continue
                rows = json.loads(encoded)
                modules.append(
                    dict(
                        name=key,
                        created=len(rows),
                        pending=sum(bool(r.get("pending")) for r in rows),
                        abnormal=sum(bool(r.get("abnormal")) for r in rows),
                    )
                )
        cards = [{"label": "业务模块", "value": len(modules)}]
        for field, label in [
            ("created", "记录总数"),
            ("pending", "待处理"),
            ("abnormal", "异常量"),
        ]:
            cards.append({"label": label, "value": sum(row[field] for row in modules)})
        return {"cards": cards, "modules": modules}

    # ---- 跨模块查询方法 ----

    def cross_query(self, *modules: str) -> dict[str, list[dict]]:
        """批量加载多个模块的数据，返回 {模块名: [记录, ...]}。

        用于跨模块聚合分析，避免多次独立调用 rows()。
        """
        result: dict[str, list[dict]] = {}
        with closing(self.connect()) as db:
            placeholders = ",".join("?" * len(modules)) if modules else ""
            rows = db.execute(
                f"SELECT name, records FROM modules WHERE name IN ({placeholders})",
                modules,
            ).fetchall()
            loaded = {row[0]: json.loads(row[1]) for row in rows}
        for mod in modules:
            result[mod] = loaded.get(mod, [])
        return result

    def find_by_field(self, module: str, field: str, value: str) -> list[dict]:
        """按字段名和值在指定模块中查找匹配记录。

        >>> store.find_by_field("water_level", "关联测站", "三峡坝前水文站")
        [{"id": 1, "关联测站": "三峡坝前水文站", ...}, ...]
        """
        return [r for r in self.rows(module) if r.get(field) == value]

    def stations_by_basin(self) -> dict[str, list[dict]]:
        """按所在流域对所有测站分组，返回 {流域名: [测站记录, ...]}。"""
        basins: dict[str, list[dict]] = {}
        for st in self.rows("station_register"):
            basin = st.get("所在流域", "未知流域")
            basins.setdefault(basin, []).append(st)
        return basins

    def chain_data(self, chain: str) -> dict[str, list[dict]]:
        """根据链路标识加载关联数据。

        - "hydrology": stations, water_level, flow_rate, rainfall_monitor, flood_warning, report_telegram
        - "water_quality": water_quality, pollution_event, basin_survey
        - "sediment": sediment_test, flow_rate, water_resource, station_register
        - "reservoir": reservoir_oper, water_level, flood_warning, station_register
        - "groundwater": groundwater_level, water_resource, expend_budget
        - "management": instrument_calib, emergency_drill, hydrology_archive, public_service

        返回 dict[str, list[dict]]，每个 key 是模块名，value 是该模块的所有记录。
        """
        chains: dict[str, list[str]] = {
            "hydrology": [
                "station_register", "water_level", "flow_rate",
                "rainfall_monitor", "flood_warning", "report_telegram",
            ],
            "water_quality": ["water_quality", "pollution_event", "basin_survey"],
            "sediment": ["sediment_test", "flow_rate", "water_resource", "station_register"],
            "reservoir": ["reservoir_oper", "water_level", "flood_warning", "station_register"],
            "groundwater": ["groundwater_level", "water_resource", "expend_budget"],
            "management": ["instrument_calib", "emergency_drill", "hydrology_archive", "public_service"],
        }
        modules = chains.get(chain, [])
        return self.cross_query(*modules)


store = Store()
