.PHONY: run frontend test lint format typecheck check clean migrate migration downgrade migrate-sql db-create db-seed

run:                ## backend tại http://localhost:8000 (Swagger ở /docs)
	uvicorn src.main:app --reload --host 0.0.0.0 --port 8000

frontend:           ## frontend tại http://localhost:3000 — chạy ở terminal thứ 2, song song với `make run`
	cd frontend && npm run dev

# ---- Database (Alembic) ----
migrate:            ## áp mọi migration lên DB trong DATABASE_URL
	alembic upgrade head

migration:          ## sinh migration mới: make migration m="thêm bảng x"
	alembic revision --autogenerate -m "$(m)"

downgrade:          ## lùi 1 bước
	alembic downgrade -1

migrate-sql:        ## chỉ in SQL sẽ chạy, KHÔNG kết nối DB
	alembic upgrade head --sql

# PYTHONPATH=. để script trong scripts/ import được package `src`
db-create:          ## tạo bảng thẳng từ ORM model (SQLAlchemy create_all) — không qua Alembic
	PYTHONPATH=. python scripts/init_db.py

db-seed:            ## tạo 2 tài khoản demo (admin@p034.vn / user@p034.vn) để đăng nhập thử
	PYTHONPATH=. python scripts/seed_demo.py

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
