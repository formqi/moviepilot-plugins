from collections import deque
from threading import Event, Thread

from app.schemas.types import SystemConfigKey
from app.sdk.config import settings
from app.sdk.logging import logger
from app.sdk.plugin import _PluginBase
from apscheduler.triggers.cron import CronTrigger

from . import engine
from .library import directories, scopes


class EpisodeFill(_PluginBase):
    plugin_name = "媒体库补刮"
    plugin_desc = "按媒体库或子文件夹补齐电影和电视剧元数据，保留已有内容。"
    plugin_icon = "scraper.png"
    plugin_version = "1.1.0"
    plugin_author = "formqi"
    author_url = "https://github.com/formqi/moviepilot-plugins"
    plugin_config_prefix = "episodefill_"
    plugin_order = 10
    user_level = 1
    defaults = {
        "enabled": False,
        "dry": True,
        "once": False,
        "target": "",
        "cron": "0 3 * * *",
        "fullcron": "",
        "days": 0,
        "limit": 0,
        "libraries": [],
        "folders": "",
        "server": "",
    }

    def options(self):
        available = directories(
            self.systemconfig.get(SystemConfigKey.Directories) or []
        )
        servers = {
            s["name"]: s["config"]
            for s in self.systemconfig.get(SystemConfigKey.MediaServers) or []
            if s.get("enabled") and s.get("type") == "emby"
        }
        return available, servers

    def init_plugin(self, config=None):
        self.stop_service()
        self.cancel = Event()
        self.cfg = {**self.defaults, **(config or {})}
        if self.cfg["once"]:
            self.cfg["once"] = False
            self.update_config(self.cfg)
            Thread(target=self.execute, args=("manual",), daemon=True).start()

    def get_state(self):
        return bool(self.cfg["enabled"])

    def execute(self, kind="manual"):
        cfg = self.cfg.copy()
        stop = self.cancel
        engine.BASE.mkdir(parents=True, exist_ok=True)
        try:
            available, servers = self.options()
            roots = scopes(cfg["libraries"], cfg["folders"] or "", available)
            key = cfg["server"] or (next(iter(servers)) if len(servers) == 1 else "")
            if key not in servers:
                raise ValueError("请选择已启用的 Emby 服务")
            if kind != "manual":
                cfg["target"] = ""
            if kind != "scheduled":
                cfg["days"] = 0
            for name in ("days", "limit"):
                if not str(cfg[name] or 0).isdigit():
                    raise ValueError("天数、上限只能填非负整数")
            n = len(engine.run(cfg, available, roots, servers[key], stop.is_set))
            logger.info(f"媒体库补刮完成，匹配 {n} 项")
        except BlockingIOError:
            engine.record("已有补刮任务，跳过本次请求")
        except Exception as exc:
            msg = (
                str(exc)
                if type(exc) is ValueError and str(exc)[:1] in "请所未天检"
                else type(exc).__name__
            )
            engine.record("任务中断 " + msg)
            logger.error("媒体库补刮 " + msg)

    def get_service(self):
        if not self.get_state():
            return []
        jobs = []
        for key, name, field in [
            ("scheduled", "媒体库补刮", "cron"),
            ("full", "媒体库全量检查", "fullcron"),
        ]:
            expr = (self.cfg[field] or "").strip()
            if not expr:
                continue
            try:
                trigger = CronTrigger.from_crontab(expr, timezone=settings.TZ)
            except ValueError:
                logger.error(name + " Cron 表达式错误，已跳过")
                continue
            jobs.append(
                dict(
                    id="EpisodeFill" + key,
                    name=name,
                    trigger=trigger,
                    func=self.execute,
                    kwargs={"kind": key},
                )
            )
        return jobs

    def get_form(self):
        available, servers = self.options()

        def field(kind, key, label, **props):
            return dict(component=kind, props=dict(model=key, label=label, **props))

        def row(*cols):
            return dict(
                component="VRow",
                content=[
                    dict(
                        component="VCol",
                        props=dict(cols=12, md=12 // len(cols)),
                        content=[c],
                    )
                    for c in cols
                ],
            )

        switches = [
            field("VSwitch", k, v, color="primary")
            for k, v in [
                ("enabled", "启用定时任务"),
                ("once", "立即运行一次"),
                ("dry", "仅试跑"),
            ]
        ]
        items = [
            dict(title=f"{name} · {path}", value=path)
            for path, name in available.items()
        ]
        fields = [
            row(*switches),
            row(
                field(
                    "VSelect",
                    "server",
                    "Emby 服务",
                    items=list(servers),
                    clearable=True,
                ),
                field(
                    "VSelect",
                    "libraries",
                    "MP 媒体库",
                    items=items,
                    multiple=True,
                    chips=True,
                    clearable=True,
                ),
            ),
            row(
                field(
                    "VTextarea",
                    "folders",
                    "附加文件夹，每行一个 MP 容器内绝对路径",
                    rows=2,
                )
            ),
            row(
                field("VTextField", "cron", "定时任务 Cron（分 时 日 月 周）"),
                field("VTextField", "fullcron", "全量检查 Cron（可留空）"),
            ),
            row(
                field(
                    "VTextField",
                    "days",
                    "定时检查最近多少天（0 为全部）",
                    type="number",
                    min=0,
                ),
                field(
                    "VTextField",
                    "limit",
                    "每次最多补多少项（0 为不限）",
                    type="number",
                    min=0,
                ),
            ),
            row(
                field(
                    "VTextField",
                    "target",
                    "仅本次指定片名或剧名，可留空，多个用 | 分隔",
                )
            ),
            dict(
                component="VAlert",
                props={"type": "info", "variant": "tonal"},
                text="媒体库与文件夹取并集。只扫子目录时请清空媒体库选择。立即运行保存后自动复位，不受天数限制。仅试跑不会写入。周日用 sun。只处理 Emby 已入库且有 NFO 的本地电影和分集。",
            ),
        ]
        return [dict(component="VForm", content=fields)], {
            **self.defaults,
            "server": next(iter(servers)) if len(servers) == 1 else "",
        }

    def get_api(self):
        return []

    def get_page(self):
        path = engine.BASE / "history.log"
        lines = ["暂无记录"]
        if path.exists():
            with path.open() as f:
                lines = deque(f, 60)
        return [
            {
                "component": "div",
                "text": s.strip()
                .replace("title", "标题")
                .replace("plot", "简介")
                .replace("image", "剧照"),
            }
            for s in reversed(lines)
        ]

    def stop_service(self):
        if hasattr(self, "cancel"):
            self.cancel.set()
