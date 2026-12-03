"""Desktop lifecycle policy over Ada's existing child-process controller."""
import asyncio

from control_channel import RESTART_EXIT_CODE
from modules.control_bot import AdaProcess


class Supervisor:
    def __init__(self, endpoint, output):
        self.ada = AdaProcess(endpoint, output)
        self.enabled = False
        self.state = 'stopped'
        self.failures = 0
        self.retry_at = 0
        self.ready_at = None
        self.exit_code = None

    async def action(self, action):
        self.enabled = False
        if action in ('stop', 'restart'):
            await self.ada.stop()
            self.state = 'stopped'
        if action in ('start', 'restart'):
            self.failures = self.retry_at = 0
            self.ready_at = self.exit_code = None
            self.enabled = True
            if not self.ada.alive():
                self.ada.child = None
            await self.tick()

    async def tick(self):
        now = asyncio.get_running_loop().time()
        if self.ada.alive():
            try:
                self.state = await self.ada.call('status', timeout=0.5)
            except (OSError, ValueError, TimeoutError):
                self.state = 'starting'
            if self.state == 'ready':
                if self.ready_at is None:
                    self.ready_at = now
                elif now - self.ready_at >= 300:
                    self.failures = 0
            return
        if self.ada.external_running():
            self.enabled = False
            self.state = 'external'
            return
        if self.state == 'external':
            self.state = 'stopped'
        if not self.enabled:
            return
        if self.ada.child is not None:
            self.exit_code = self.ada.child.returncode
            self.ada.child = None
            self.ready_at = None
            if self.exit_code == 0:
                self.enabled = False
                self.state = 'stopped'
                return
            if self.exit_code != RESTART_EXIT_CODE:
                self.failures += 1
                if self.failures >= 5:
                    self.enabled = False
                    self.state = 'failed'
                    return
                self.retry_at = now + 5 * 2 ** (self.failures - 1)
                self.state = 'retry'
        if now >= self.retry_at:
            try:
                await self.ada.start()
            except OSError:
                self.enabled = False
                self.state = 'failed'
                raise
            self.state = 'starting' if self.ada.alive() else 'external'
