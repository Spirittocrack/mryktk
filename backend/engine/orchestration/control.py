# free signals: https://194-242-56-10.sslip.io/m/gh
"""持久化干预指令处理。

暂停/恢复/紧急停止先写入数据库，engine 在每个 tick 消费待处理指令。
因此 api 与 engine 跨进程一致，服务重启后也不会丢失暂停状态或待执行撤单。
"""

from __future__ import annotations

from common.enums import ControlCommand
from engine.dal.repositories import OrderRepository, RuntimeStateRepository
from engine.domain.order.manager import OrderManager
from pkg.logging import get_logger

log = get_logger(__name__)


class ControlHandler:
    """持久化控制状态，并在 engine 侧执行需要访问交易网关的动作。"""

    def __init__(
        self,
        account_id: str,
        runtime_repo: RuntimeStateRepository,
        order_repo: OrderRepository | None = None,
        order_mgr: OrderManager | None = None,
    ) -> None:
        self.account_id = account_id
        self._runtime = runtime_repo
        self._repo = order_repo
        self._order_mgr = order_mgr

    @property
    def new_orders_allowed(self) -> bool:
        return bool(self._runtime.load(self.account_id)["new_orders_allowed"])

    def submit(self, cmd: ControlCommand, issued_by: str = "user") -> dict:
        """API 侧提交命令；先保存最终开仓状态，需要网关动作时再入队。"""
        allowed = cmd == ControlCommand.RESUME
        self._runtime.set_new_orders_allowed(self.account_id, allowed)
        command_id = self._runtime.enqueue_control(self.account_id, cmd.value, issued_by)
        log.info(
            "control queued account_id=%s command=%s command_id=%d",
            self.account_id,
            cmd.value,
            command_id,
        )
        return {
            "accepted": True,
            "command_id": command_id,
            "new_orders_allowed": allowed,
        }

    def pause(self) -> None:
        self._runtime.set_new_orders_allowed(self.account_id, False)
        log.info("strategy paused account_id=%s", self.account_id)

    def resume(self) -> None:
        self._runtime.set_new_orders_allowed(self.account_id, True)
        log.info("strategy resumed account_id=%s", self.account_id)

    def emergency_stop(self) -> dict:
        """紧急停止：持久化停新单，并由 engine 撤销可撤未成交单。"""
        self._runtime.set_new_orders_allowed(self.account_id, False)
        cancelled: list[str] = []
        if self._repo is not None and self._order_mgr is not None:
            for order in self._repo.list_open_orders(self.account_id):
                if self._order_mgr.cancel(order["client_order_id"]):
                    cancelled.append(order["client_order_id"])
        log.info("emergency stop account_id=%s cancelled=%d", self.account_id, len(cancelled))
        return {"new_orders_allowed": False, "cancelled_orders": cancelled}

    def apply(self, cmd: ControlCommand) -> dict:
        """在当前进程执行命令，供 engine 消费与单进程测试使用。"""
        dispatch = {
            ControlCommand.PAUSE: lambda: (self.pause(), {"paused": True})[1],
            ControlCommand.RESUME: lambda: (self.resume(), {"paused": False})[1],
            ControlCommand.EMERGENCY_STOP: self.emergency_stop,
        }
        action = dispatch.get(cmd)
        if action is None:
            return {"error": f"unknown command {cmd}"}
        return action()

    def consume_pending(self) -> int:
        """按数据库顺序消费待处理命令；失败保留为 FAILED 便于审计。"""
        processed = 0
        for item in self._runtime.list_pending_controls(self.account_id):
            try:
                self.apply(ControlCommand(item["command"]))
            except Exception:
                self._runtime.mark_control(item["id"], "FAILED")
                log.exception(
                    "control failed account_id=%s command_id=%d",
                    self.account_id,
                    item["id"],
                )
                continue
            self._runtime.mark_control(item["id"], "DONE")
            processed += 1
        return processed
