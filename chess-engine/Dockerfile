FROM python:3.12-slim
WORKDIR /app
COPY chess-engine/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY chess-engine/engine ./engine
COPY chess-engine/static ./static
COPY chess-engine/server.py chess-engine/pgnparse.py chess-engine/lichess.py chess-engine/recognize.py chess-engine/explorer.py chess-engine/puzzles.py ./
COPY chess-engine/data ./data
ENV PORT=8000 PYTHONUNBUFFERED=1
EXPOSE 8000
CMD ["python", "server.py"]
