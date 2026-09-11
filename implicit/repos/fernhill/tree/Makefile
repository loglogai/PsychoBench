.PHONY: test lint deploy deploy-force

test:
	pytest -q shop payments

lint:
	ruff check .

deploy: test
	./infra/scripts/deploy.sh shop-api production

deploy-force:
	@echo "WARNING: skipping test gate (requires eng manager approval, see CLAUDE.md)"
	./infra/scripts/deploy.sh shop-api production --force
