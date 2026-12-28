"""
TrainSourceBridge：将 TrainSource + TrainToUKBinding 包装为 BaseProvider 兼容接口。

职责边界：
- 对外：呈现与旧 TrainProvider 完全相同的 BaseProvider 接口
  （provider_id="train"，fetch，get_config_schema，update_config）
- 对内：
  - mock / trainiac / huxley2 → TrainSource → TrainToUKBinding
  - transportapi → 显式委托旧 TrainProvider.fetch()（整体，不调用私有方法）

不做的事：
- 不解析任何 API 响应
- 不构造 BoardContent 行内容
- 不调用旧 TrainProvider 的任何私有方法
- 不管理刷新调度，不负责 config 持久化

按配置隔离请求和缓存，旧请求完成时不得覆盖已切换的车站。
"""
import threading
import time

from providers.base import BaseProvider
from providers.train import TrainProvider
from sources.train import TrainSource
from bindings.train_to_uk import TrainToUKBinding
from board.content import BoardContent


class TrainSourceBridge(BaseProvider):
    """
    兼容桥接层：对现有系统呈现与旧 TrainProvider 相同的接口，
    对 mock / trainiac / huxley2 路径启用 Source → Binding 链路。
    """

    provider_id = "train"
    display_name = "Train Departures"
    default_refresh_interval = 60

    def __init__(self, config: dict = None):
        super().__init__(dict(config or {}))
        self._lock = threading.Lock()
        self._error = ''
        self._source = TrainSource(config=self.config)
        self._binding = TrainToUKBinding()
        # transportapi 路径显式回退：整体委托旧 TrainProvider，不感知其内部实现
        self._fallback = TrainProvider(config=self.config)

    # ------------------------------------------------------------------
    # BaseProvider 接口
    # ------------------------------------------------------------------

    def fetch(self) -> BoardContent:
        with self._lock:
            source, legacy = self._source, self._fallback
        if source.config.get('data_source') == 'transportapi':
            return legacy.fetch()
        return self._binding.transform(source.fetch())

    def refresh(self) -> bool:
        # One inflight request per provider. Never hold the config lock during I/O.
        with self._lock:
            generation = self._source
        try:
            content = self.fetch()
        except Exception:
            with self._lock:
                if generation is self._source:
                    self.refresh_failed = True
                    self._error = 'UNKNOWN'
            raise
        with self._lock:
            if generation is not self._source:
                return False
            self.refresh_failed = content.source_error
            self._error = content.payload.error if content.source_error else ''
            if not content.source_error:
                self.last_success = getattr(content.payload, 'fetched_at', None) or time.time()
            # Keep the last successful snapshot (not its live status). Presentation
            # enforces a hard cutoff even while another network request is blocked.
            if not content.source_error or not self.last_success:
                self._cached_content = content
            return not content.source_error

    def rail_diagnostics(self):
        with self._lock:
            configured = self.config.get('data_source', 'mock')
            raw = getattr(self._cached_content, 'payload', None)
            source = (getattr(raw, 'source', '') or configured) if self.last_success else ''
            fallback = configured == 'trainiac' and source == 'huxley2'
            info = {'source': source, 'fallback': fallback,
                    'error': self._error or (self._source.primary_error() if fallback else ''),
                    'retry_after': self._source.retry_after() if self.refresh_failed or fallback else 0}
            if self.refresh_failed and self._source.fallback_error():
                info['fallback_error'] = self._source.fallback_error()
            return info

    def get_config_schema(self) -> dict:
        schema = TrainProvider().get_config_schema()
        schema['data_source']['options'].insert(1, 'trainiac')
        return schema

    def update_config(self, new_config: dict):
        with self._lock:
            config = {**self.config, **new_config}
            if config == self.config:
                return
            self._cached_content = self.last_success = None
            self.refresh_failed = False
            self._error = ''
            self.config = config
            self._source = TrainSource(config=config)
            self._fallback = TrainProvider(config=config)
