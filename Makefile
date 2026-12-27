.PHONY: setup api web dev build collect run test

setup:            ## Install backend + frontend dependencies and the PDF browser
	cd backend && uv sync && uv run playwright install chromium
	cd frontend && npm install
	@test -f .env || cp .env.example .env
	@echo "Next: put your Anthropic API key in .env, then run: make build && make api"

api:              ## API server on http://localhost:8000
	cd backend && uv run jobapp serve --reload

web:              ## Dashboard dev server on http://localhost:5173
	cd frontend && npm run dev

dev:              ## API + dashboard together
	$(MAKE) -j2 api web

build:            ## Build the dashboard so the API serves it at http://localhost:8000
	cd frontend && npm run build

collect:          ## Pull jobs from every board (no API key needed)
	cd backend && uv run jobapp collect

run:              ## Collect, score and tailor
	cd backend && uv run jobapp run

test:
	cd backend && uv run pytest -q
	cd frontend && npm run build
