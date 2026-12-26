"""Global programme scheduler: one worker process advances every programme.

Each cycle, for every programme that has runnable work:
  1. acquire a programme-specific lease (two workers never run one programme),
  2. build a scoped Engine for it,
  3. run one bounded engine pass (leases inside tasks prevent duplicate work),
  4. release the lease and move to the next programme.

Recoverable failures are logged and backed off; the loop survives provider
outages and keeps cycling. Worker health is persisted for operators.
"""
import asyncio
import os
from datetime import datetime, timezone

from . import leases
from .adapters import Live, Simulator
from .engine import Engine


class ProgrammeScheduler:
    def __init__(self, store, model=None, parallel=3, worker_id=None,
                 programme_ids=None, live=None):
        self.store = store
        self.model = model
        self.parallel = parallel
        self.worker_id = worker_id or leases.worker_id()
        self.programme_ids = list(programme_ids or [])
        self.live = live                       # None -> per-programme mode
        self.failures = 0

    def _adapter_for(self, programme):
        live = self.live
        if live is None:
            live = (programme or {}).get("mode") == "live"
        return Live(self.store) if live else Simulator(self.store)

    def _programmes(self):
        from .runtime import PROGRAMME
        token = PROGRAMME.set(None)          # list ALL programmes, unscoped
        try:
            if self.programme_ids:
                return [self.store.get(pid) for pid in self.programme_ids
                        if self.store.get(pid)]
            return self.store.find("programme")
        finally:
            PROGRAMME.reset(token)

    async def cycle(self):
        """One pass over all programmes. Returns the ids that ran."""
        ran = []
        for prog in self._programmes():
            pid = prog["id"]
            if not leases.has_runnable_work(self.store, pid):
                continue
            name = f"programme:{pid}"
            if not leases.claim_lease(self.store, name, self.worker_id):
                continue                        # another worker holds this programme
            hb = None
            try:
                # Keep the programme lease alive for the duration of the pass.
                # The heartbeat is raced against engine.run(): the moment it
                # reports lease loss the whole programme pass is cancelled —
                # a stale worker must not keep executing side effects.
                stop = asyncio.Event()
                errors = {"n": 0}

                async def _beat():
                    while not stop.is_set():
                        try:
                            await asyncio.wait_for(
                                stop.wait(), timeout=leases.PROGRAMME_LEASE_SECONDS / 3)
                        except asyncio.TimeoutError:
                            pass
                        if stop.is_set():
                            return
                        try:
                            ok = leases.heartbeat_lease(
                                self.store, name, self.worker_id)
                            errors["n"] = 0
                        except Exception:
                            # Bounded grace for transient DB errors, then
                            # fail closed rather than run lease-less forever.
                            errors["n"] += 1
                            ok = errors["n"] < 3
                        if not ok:
                            return                 # lease lost

                hb = asyncio.create_task(_beat())
                engine = Engine(self.store, self._adapter_for(prog),
                                model=self.model, parallel=self.parallel,
                                programme_id=pid, worker_id=self.worker_id)
                run_task = asyncio.create_task(engine.run())
                done, _ = await asyncio.wait(
                    {run_task, hb}, return_when=asyncio.FIRST_COMPLETED)
                if not run_task.done():
                    # heartbeat finished first: programme lease lost.
                    run_task.cancel()
                    try:
                        await run_task
                    except BaseException:
                        pass
                    print(f"  programme {pid}: lease lost; pass cancelled")
                    try:
                        self.store.add(
                            "run_log", level="warn", agent="scheduler",
                            message=f"programme {pid}: lease lost; pass cancelled",
                            programme_id=pid)
                    except Exception:
                        pass
                else:
                    await run_task            # propagate engine errors
                    ran.append(pid)
            finally:
                if hb is not None:
                    # stop the heartbeat before releasing
                    hb.cancel()
                    try:
                        await hb
                    except asyncio.CancelledError:
                        pass
                    except Exception:
                        pass
                leases.release_lease(self.store, name, self.worker_id)
        return ran

    def _health(self, status, error="", ran=0):
        try:
            self.store.add("worker_health", id="scheduler",
                           worker=self.worker_id, status=status,
                           programmes_ran=ran, last_error=error,
                           last_cycle_at=datetime.now(timezone.utc).isoformat(
                               timespec="seconds"))
        except Exception:
            pass

    async def run_forever(self, interval=60, max_cycles=None):
        cycles = 0
        while max_cycles is None or cycles < max_cycles:
            try:
                ran = await self.cycle()
                self.failures = 0
                self._health("ok", ran=len(ran))
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.failures += 1
                delay = min(300, interval * (2 ** min(self.failures, 4)))
                print(f"  scheduler cycle failed ({self.failures}x): "
                      f"{type(exc).__name__}: {exc}; backing off {delay:.0f}s")
                try:
                    self.store.add(
                        "run_log", level="error", agent="scheduler",
                        message=f"scheduler cycle failed ({self.failures}x): "
                                f"{type(exc).__name__}: {exc}; "
                                f"backing off {delay:.0f}s",
                        error=type(exc).__name__)
                except Exception:
                    pass
                self._health("error", f"{type(exc).__name__}: {exc}"[:400])
                try:
                    await asyncio.sleep(delay)
                except asyncio.CancelledError:
                    raise
                cycles += 1
                continue
            cycles += 1
            if max_cycles is not None and cycles >= max_cycles:
                break
            try:
                await asyncio.sleep(interval)
            except asyncio.CancelledError:
                raise
