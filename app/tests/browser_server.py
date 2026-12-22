"""Test-only process adapter for the shell-based fake hass on all platforms."""
import asyncio
import sys
from pathlib import Path

from vacuum.main import app
from vacuum.ha_local import LocalHA

FAKE = Path(__file__).with_name("fake_ha.py")


class FixtureHA(LocalHA):
    async def engines(self):
        return {"python":{"available":FAKE.is_file()}, "docker":{"available":False}}

    def hass_bin(self):
        return FAKE

    async def install_first_start(self, engine):
        # The fixture runs on the standard library, without HA dependencies.
        assert engine == "python" and FAKE.is_file()

    async def _spawn(self, engine):
        assert engine == "python"
        self.proc = await asyncio.create_subprocess_exec(
            sys.executable, str(FAKE), "-c", str(self.config_dir))


app.state.local_ha = FixtureHA()
