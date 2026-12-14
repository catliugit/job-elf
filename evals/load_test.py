"""Concurrency test: N users message Job Elf at the same time, like the live agent (asyncio + to_thread)."""
import asyncio, json, os, statistics, sys, time
sys.path[:0] = ["/Users/catliu/code/job-elf", "/Users/catliu/code/job-elf/evals/regression"]
os.chdir("/Users/catliu/code/job-elf")
import logging; logging.disable(logging.WARNING)
import sources
sources.save_snapshot = lambda *a, **k: None
sources.refresh_index = lambda *a, **k: 0
sources.start_background_index = lambda *a, **k: None
sources.warm_up = lambda *a, **k: None
sources.load_snapshot(); sources.set_enabled(True)
import visa
visa.download = lambda *a, **k: False; visa.start_background = lambda *a, **k: None; visa.load_csv()
import agent

ASKS = [("Data analyst jobs in Manchester, SQL and Python", "manchester"), ("Nurse jobs in Birmingham", "birmingham"),
        ("Junior graphic designer in London", "london"), ("Chef jobs in Bristol", "bristol"),
        ("Primary teacher jobs in Leeds", "leeds"), ("Software engineer in Glasgow", "glasgow"),
        ("Accountant jobs in Edinburgh", "edinburgh"), ("Care worker jobs in Cardiff", "cardiff"),
        ("Marketing jobs in Newcastle", "newcastle"), ("Product manager jobs in Dublin", "dublin")]


async def one(i, text, city):
    sender = f"load-{i}"
    agent.forget_sender(sender)
    t = time.perf_counter()
    r = await asyncio.to_thread(agent.route_message, text, sender)
    dt = time.perf_counter() - t
    body = json.dumps(r, ensure_ascii=False).lower()
    st = agent._get_state(sender)
    # cross-talk: my reply/state must be about my city, not someone else's
    others = [c for _, c in ASKS if c != city and c in str(st.get("city") or st.get("place") or "").lower()]
    return dt, city in body, not others, text


async def wave(n):
    jobs = [one(i, *ASKS[i % len(ASKS)]) for i in range(n)]
    t = time.perf_counter()
    res = await asyncio.gather(*jobs)
    wall = time.perf_counter() - t
    lat = sorted(r[0] for r in res)
    return {"users": n, "wall_s": round(wall, 2), "p50_s": round(statistics.median(lat), 2),
            "p95_s": round(lat[int(len(lat) * .95) - 1], 2), "max_s": round(lat[-1], 2),
            "over_15s": sum(x > 15 for x in lat), "city_shown": sum(r[1] for r in res), "no_crosstalk": sum(r[2] for r in res)}


async def main():
    for n in (1, 5, 10, 20, 40):
        print(json.dumps(await wave(n)), flush=True)

asyncio.run(main())
