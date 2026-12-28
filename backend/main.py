from fastapi import FastAPI

app = FastAPI(title="The Human Record")


@app.get("/healthz")
async def health() -> dict[str, str]:
    return {"status": "ok"}
