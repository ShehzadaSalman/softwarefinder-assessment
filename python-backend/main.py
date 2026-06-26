import uvicorn

if __name__ == "__main__":
    uvicorn.run(
        "app.main:app",
        host="0.0.0.0",
        port=8000,
        reload=True,
        # The SQLite DB lives under data/ inside the project; without this the
        # dev reloader fires on every transcript write mid-call.
        reload_excludes=["data/*", "*.db", "*.db-journal", "*.wav"],
    )
