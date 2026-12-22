"""Exercise the real engine and UI with a predictable device response."""
from vacuum.app import create_app
from vacuum.controls import ControlRejected
from vacuum.providers import Simulator


class SlowRobot(Simulator):
    refused=False

    async def execute(self,action,args):
        if action=="start" and not self.refused:
            self.refused=True
            raise ControlRejected("Проверьте бак для воды.")
        return {"accepted":True}


app=create_app(SlowRobot(),token="")


@app.middleware("http")
async def shorten_observation(req,call_next):
    req.app.state.engine.outcome_seconds=8
    return await call_next(req)
