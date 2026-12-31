# Structure adapted from the workshop repository (see NOTICE.md).
FROM python:3.13-slim AS base
WORKDIR /opt/program
COPY requirements.txt .
RUN python -m pip install --no-cache-dir -r requirements.txt
ENV PYTHONUNBUFFERED=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1

# Used by both the training job and the evaluation job.
FROM base AS training
COPY model/train.py model/evaluate.py ./
ENV TRAIN_DATA=/opt/ml/input/data/train/train.csv MODEL_DIR=/opt/ml/model
ENTRYPOINT ["python", "train.py"]

FROM base AS serving
COPY model/serve.py ./
EXPOSE 8080
ENTRYPOINT ["python", "serve.py"]
CMD ["serve"]
