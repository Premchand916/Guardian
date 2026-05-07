from fastapi import FastAPI

app = FastAPI(title="GUARDIAN Orchestrator")


@app.get("/health")
async def health():
    return {"status": "ok", "service": "orchestrator"}
