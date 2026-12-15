FROM python:3.13-slim
WORKDIR /app
COPY backend/pyproject.toml backend/pyproject.toml
COPY backend/ipo_intel backend/ipo_intel
RUN pip install --no-cache-dir -e "backend" \
    fastapi "uvicorn[standard]" "sqlalchemy>=2" "psycopg[binary]" pydantic pydantic-settings anthropic pymupdf httpx \
    sse-starlette python-multipart jinja2 markdown pandas numpy scikit-learn lightgbm xgboost catboost shap scipy \
    pyarrow openpyxl joblib rapidfuzz
COPY scripts scripts
COPY docs docs
# data/ (processed parquet, trained models, reports) is mounted as a volume, never baked into the image.
ENV IPO_DATABASE_URL=postgresql+psycopg://ipo:ipo@db:5432/ipo_intel
WORKDIR /app/backend
EXPOSE 8000
# ANTHROPIC_API_KEY is passed at runtime through the environment (never in this file or the image).
CMD ["uvicorn", "ipo_intel.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
