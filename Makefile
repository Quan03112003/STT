.PHONY: run test lint format typecheck check clean migrate migration downgrade migrate-sql db-create

run:
	uvicorn src.main:app --reload --host 0.0.0.0 --port 8000

# ---- Database (Alembic) ----
migrate:            ## áp mọi migration lên DB trong DATABASE_URL
	alembic upgrade head

migration:          ## sinh migration mới: make migration m="thêm bảng x"
	alembic revision --autogenerate -m "$(m)"

downgrade:          ## lùi 1 bước
	alembic downgrade -1

migrate-sql:        ## chỉ in SQL sẽ chạy, KHÔNG kết nối DB
	alembic upgrade head --sql

db-create:          ## tạo bảng thẳng từ ORM model (SQLAlchemy create_all) — không qua Alembic
	python scripts/init_db.py

test:
	pytest tests/ -v

lint:
	ruff check src/ tests/

format:
	ruff format src/ tests/

typecheck:
	mypy src/

check: lint format test

clean:
	find . -type d -name __pycache__ -exec rm -rf {} +
	find . -type d -name .pytest_cache -exec rm -rf {} +
	find . -type d -name .ruff_cache -exec rm -rf {} +
