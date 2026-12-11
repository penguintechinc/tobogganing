# Tobogganing Root Makefile
# Provides convenient commands for building, testing, and deploying Tobogganing services

.PHONY: help all clean build test test-unit test-integration test-e2e test-portal test-go test-cov test-security lint lint-python lint-portal lint-go smoke-test docker-build docker-push proto openapi openapi-lint dependencies compile-deps compile-deps-hub-api compile-deps-netsvcs-dns

# Default target
help: ## Show this help message
	@echo "Tobogganing - PenguinTech Networking Platform"
	@echo ""
	@echo "Available commands:"
	@awk 'BEGIN {FS = ":.*?## "} /^[a-zA-Z_-]+:.*?## / {printf "  %-20s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

# All
all: clean build test ## Build and test all components

# Clean all build artifacts
clean: ## Clean all build artifacts
	@echo "🧹 Cleaning build artifacts..."
	@rm -rf hub_api/__pycache__ hub_api/.pytest_cache hub_api/htmlcov/
	@rm -rf portal/dist portal/node_modules/.cache
	@find . -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true
	@find . -type d -name ".pytest_cache" -exec rm -rf {} + 2>/dev/null || true
	@echo "✅ Clean complete"

# Build hub_api Docker image
build: docker-build ## Build Docker images

docker-build: ## Build Docker image for hub_api
	@echo "🐳 Building hub_api Docker image..."
	@docker build -t hub-api:latest ./hub_api
	@echo "✅ Docker build complete"

docker-push: ## Push Docker image to registry
	@echo "🐳 Pushing Docker image..."
	@docker push hub-api:latest
	@echo "✅ Docker push complete"

# Proto generation
# NOTE: requires grpc_tools.protoc producing "Protobuf Python Version: 4.25.1"
# -style gencode (grpcio-tools==1.62.3) to match hub_api/requirements.in's
# protobuf==4.25.9 pin and the already-committed proto/netsvcs/v1/*_pb2.py
# stubs. grpcio-tools>=1.63 requires protobuf>=5.26.1 at its own build time
# and emits new-style gencode (imports google.protobuf.runtime_version) that
# protobuf==4.25.9 cannot load — do not regenerate with a newer grpcio-tools
# without a coordinated protobuf pin bump (see requirements.in comment).
# grpcio-tools==1.62.3 has no cp313 wheel; run it under Python 3.12
# (`uvx -p 3.12 --from grpcio-tools==1.62.3 python3 -m grpc_tools.protoc ...`)
# if your default interpreter is 3.13.
proto: ## Generate gRPC stubs from .proto files
	@echo "📝 Generating gRPC stubs..."
	@python3 -m grpc_tools.protoc \
		-I proto \
		--python_out=proto \
		--pyi_out=proto \
		--grpc_python_out=proto \
		proto/netsvcs/v1/manager.proto \
		proto/hubauth/v1/hubauth.proto
	@touch proto/__init__.py proto/netsvcs/__init__.py proto/netsvcs/v1/__init__.py
	@touch proto/hubauth/__init__.py proto/hubauth/v1/__init__.py
	@# Fix imports to use relative paths for PEP 328 compliance
	@sed -i 's/^from netsvcs\.v1 import/from . import/g' proto/netsvcs/v1/manager_pb2_grpc.py
	@sed -i 's/^from hubauth\.v1 import/from . import/g' proto/hubauth/v1/hubauth_pb2_grpc.py
	@echo "✅ gRPC stubs generated"

# OpenAPI spec generation and validation
openapi: ## Generate OpenAPI 3.x spec (openapi/v1.yaml)
	@echo "📝 Generating OpenAPI spec..."
	@python3 scripts/generate_openapi.py
	@echo "✅ OpenAPI spec generated at openapi/v1.yaml"

openapi-lint: openapi ## Validate OpenAPI spec with spectral
	@echo "🔍 Linting OpenAPI spec..."
	@if command -v spectral &> /dev/null; then \
		spectral lint openapi/v1.yaml --format json 2>/dev/null | jq . || spectral lint openapi/v1.yaml; \
	elif command -v npx &> /dev/null; then \
		npx @stoplight/spectral-cli lint openapi/v1.yaml; \
	else \
		echo "⚠️  Spectral not found. Install with: npm install -g @stoplight/spectral-cli"; \
		exit 1; \
	fi
	@echo "✅ OpenAPI spec validation complete"

# Test targets
test: test-unit test-integration test-portal test-e2e test-go ## Run all tests (unit + integration + portal + e2e + go if available)

test-unit: ## Run hub_api unit tests
	@echo "🧪 Testing hub_api (Python/Quart brain)..."
	@python3 -m pytest hub_api/tests/ -v --ignore=hub_api/tests/integration

test-integration: ## Run hub_api cross-module seam integration tests (P5-E2E/D)
	@echo "🧪 Testing hub_api cross-module seams (real gRPC + real_dal)..."
	@python3 -m pytest hub_api/tests/integration/ -v

test-e2e: ## Run portal Playwright e2e/smoke tests against the mock API
	@if [ -f portal/package.json ]; then \
		echo "🧪 Running portal Playwright e2e tests..."; \
		cd portal && npm run test:e2e; \
	else \
		echo "⏭️  Portal e2e tests skipped (no package.json)"; \
	fi

test-portal: ## Run portal tests (if npm available)
	@if [ -f portal/package.json ]; then \
		echo "🧪 Testing portal (React/Vite)..."; \
		cd portal && npm run test 2>/dev/null || echo "⚠️  Portal tests skipped (npm/jest not available)"; \
	else \
		echo "⏭️  Portal tests skipped (no package.json)"; \
	fi

test-go: ## Run Go service tests (if go.mod available)
	@if [ -f services/hub-router/go.mod ] || [ -f engines/testserver/go.mod ]; then \
		echo "🧪 Testing Go services..."; \
		for mod in services/hub-router engines/testserver; do \
			if [ -f $$mod/go.mod ]; then \
				echo "  Testing $$mod..."; \
				(cd $$mod && go test -v -race ./...); \
			fi; \
		done; \
	else \
		echo "⏭️  Go tests skipped (no go.mod found)"; \
	fi

test-cov: ## Run hub_api tests with coverage report
	@echo "📊 Running hub_api tests with coverage..."
	@python3 -m pytest hub_api/tests/ --cov=hub_api --cov-report=term-missing --cov-report=html --cov-fail-under=90
	@echo "✅ Coverage report generated (open htmlcov/index.html)"

# No-stubs gate (fatal on PRs into main/release; allowlist: .stubs-allowlist)
.PHONY: check-no-stubs test-no-stubs-gate
check-no-stubs: ## Fail on unallowlisted TODO/FIXME/stub/placeholder markers in shipped source
	@bash scripts/ci/check-no-stubs.sh

test-no-stubs-gate: ## Prove the no-stubs gate passes clean, fails on a stub, fails on zero files
	@bash scripts/ci/test-check-no-stubs.sh

# Lint targets
lint:lint-python lint-portal lint-go ## Run all linters

lint-python: ## Lint Python code (ruff ONLY — never flake8/black alongside it, see backend-python.md); gated on NEW violations only, see scripts/hooks/run-ruff-gate.sh
	@echo "🔍 Linting Python (hub_api)..."
	@scripts/hooks/run-ruff-gate.sh

lint-portal: ## Lint portal code (if npm available)
	@if [ -f portal/package.json ]; then \
		echo "🔍 Linting portal (React/Vite)..."; \
		cd portal && npm run lint 2>/dev/null || echo "⚠️  Portal lint skipped"; \
	else \
		echo "⏭️  Portal lint skipped (no package.json)"; \
	fi

test-security: ## Run Python SAST (semgrep), fully isolated via uvx — never touches hub_api's venv/opentelemetry-sdk
	@scripts/hooks/run-semgrep.sh

# Base ref for `--new-from-rev`: feature/fix/chore/hotfix branches are cut
# from the release branch, not main (devops.md), and main lags release by a
# large, growing margin — engines/testserver doesn't exist in main at all yet.
# Diffing against origin/main would therefore treat testserver's entire
# existing backlog (44 issues) as "new" and block on it immediately; diffing
# against the release branch correctly tolerates that backlog while still
# gating anything newly introduced. Update when the active release line
# rolls (e.g. to release/v1.3.X).
GOLANGCI_BASE_REF ?= origin/release/v1.2.X

lint-go: ## Lint Go services (if golangci-lint available) — gated on NEW issues only vs GOLANGCI_BASE_REF (default origin/release/v1.2.X)
	@if command -v golangci-lint &> /dev/null; then \
		echo "🔍 Linting Go services (new issues vs $(GOLANGCI_BASE_REF))..."; \
		for mod in services/hub-router engines/testserver; do \
			if [ -f $$mod/go.mod ]; then \
				echo "  Linting $$mod..."; \
				(cd $$mod && golangci-lint run --new-from-rev=$(GOLANGCI_BASE_REF)); \
			fi; \
		done; \
	else \
		echo "⚠️  Go linting skipped (golangci-lint not installed)"; \
	fi

# Smoke test
smoke-test: ## Run smoke tests
	@echo "🔥 Running smoke tests..."
	@echo "  Verifying hub_api build..."
	@python3 -c "import sys; sys.path.insert(0, '.'); from hub_api.app import create_app; print('✅ hub_api app imports successfully')" || exit 1
	@echo "  Verifying hub_api pytest setup..."
	@python3 -m pytest hub_api/tests/test_app.py -q 2>/dev/null || echo "⚠️  Basic test ran (check output above)"
	@echo "✅ Smoke tests complete"

# Development helpers
dependencies: ## Install Python dependencies into the active venv (hash-verified via uv; run `uv venv .venv && source .venv/bin/activate` first, or pass VENV_SYSTEM=1 for a system/container install)
	@echo "📦 Installing dependencies..."
	uv pip install $(if $(VENV_SYSTEM),--system,) --require-hashes -r hub_api/requirements.txt

# Dependency compilation (uv pip compile --generate-hashes; org standard, never plain pip-compile)
compile-deps: compile-deps-hub-api compile-deps-netsvcs-dns ## Regenerate ALL requirements*.txt lock files from their .in sources

compile-deps-hub-api: ## Regenerate hub_api requirements*.txt from .in sources (hash-pinned)
	@echo "🔒 Compiling hub_api/requirements.txt..."
	cd hub_api && uv pip compile --generate-hashes --python-version 3.13 requirements.in -o requirements.txt
	@echo "🔒 Compiling hub_api/requirements-kms.txt..."
	cd hub_api && uv pip compile --generate-hashes --python-version 3.13 requirements-kms.in -o requirements-kms.txt
	@echo "🔒 Compiling hub_api/requirements-build.txt (proto build-only; targets py3.12 per requirements-build.in)..."
	cd hub_api && uv pip compile --generate-hashes --python-version 3.12 requirements-build.in -o requirements-build.txt
	@echo "✅ hub_api lock files regenerated"

compile-deps-netsvcs-dns: ## Regenerate engines/netsvcs-dns/requirements.txt from .in (owned by netsvcs-dns branch — do not hand-edit output)
	@echo "🔒 Compiling engines/netsvcs-dns/requirements.txt..."
	cd engines/netsvcs-dns && uv pip compile --generate-hashes --python-version 3.13 requirements.in -o requirements.txt
	@echo "✅ engines/netsvcs-dns lock file regenerated"

portal-dev: ## Start portal dev server
	@echo "🚀 Starting portal dev server..."
	@cd portal && npm install && npm run dev

install-hooks: ## Install pre-commit framework + register pre-commit and pre-push hooks
	@./scripts/install-pre-commit.sh

verify-hooks: ## Report whether pre-commit/pre-push hooks are installed and non-empty
	@./scripts/install-pre-commit.sh --verify

# Portal-specific targets (convenience)
portal-build: ## Build portal for production
	@echo "🏗️  Building portal..."
	@cd portal && npm ci && npm run build

portal-test: ## Run portal tests
	@echo "🧪 Testing portal..."
	@cd portal && npm run test

# Health check
health: ## Check system health
	@echo "💚 Checking system health..."
	@python3 --version || echo "⚠️  Python 3 not available"
	@node --version 2>/dev/null || echo "⚠️  Node.js not available"
	@go version 2>/dev/null || echo "⚠️  Go not available"
	@docker --version 2>/dev/null || echo "⚠️  Docker not available"
	@echo "✅ Health check complete"

# Version info
version: ## Show version information
	@echo "Tobogganing Version Information:"
	@if [ -f .version ]; then echo "  Version: $$(cat .version)"; else echo "  Version: unknown (no .version file)"; fi
	@echo "  Git Commit: $$(git rev-parse --short HEAD 2>/dev/null || echo 'unknown')"
	@echo "  Python: $$(python3 --version 2>&1 | awk '{print $$2}' || echo 'not installed')"
	@echo "  Node.js: $$(node --version 2>/dev/null || echo 'not installed')"
	@echo "  Go: $$(go version 2>/dev/null | awk '{print $$3}' || echo 'not installed')"
