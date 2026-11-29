PY ?= python3
STACK = $(PY) lab/stack
REF ?=

.PHONY: help up down status logs reset deploy build test eval smoke redteam judge-deploy judge-rollback gameday check models v2 ollama-up ollama-down

help:            ## show this list
	@grep -E '^[a-z-]+:.*##' Makefile | sed 's/:.*##/\t/' | expand -t 18

up:              ## start production: db, mock LLM, router, wall, traffic bot, blue slot from HEAD
	@test -f .env || cp .env.example .env
	$(STACK) up

down:            ## stop everything
	$(STACK) down

status:          ## slots, versions, health and routes
	$(STACK) status

reset:           ## wipe logs, routes, flags and the database, then re-apply migrations from HEAD
	$(STACK) reset
	$(STACK) migrate --ref HEAD

deploy:          ## run YOUR pipeline: make deploy REF=<git-ref>
	bash pipeline/deploy.sh $(REF)

build:           ## build the app image like CI does (talentflow-app:latest)
	docker build -f app/Dockerfile -t talentflow-app:latest .

test:            ## unit and contract tests (needs make up)
	$(PY) -m pytest -q tests

eval:            ## full golden eval (20 cases) against the blue slot
	$(PY) lab/eval.py

smoke:           ## 10-case smoke eval, use this with real OpenRouter models
	$(PY) lab/eval.py --smoke

redteam:         ## attack production and see what gets through
	$(PY) lab/redteam.py

judge-deploy:    ## judge YOUR deploy.sh shipping a ref under live traffic (default release/v2)
	$(PY) lab/judge.py deploy --ref $(or $(REF),release/v2)

judge-rollback:  ## judge YOUR deploy.sh on a bad build: it must detect and roll back
	$(PY) lab/judge.py rollback

gameday:         ## four live pages against your production (about 9 min, FAST=1 for 3 min)
	$(PY) lab/gameday.py $(if $(FAST),--fast,)

check:           ## readiness scorecard: 10 gates, 100 points
	$(PY) lab/check.py

models:          ## list free open-weight models on OpenRouter
	$(PY) lab/models.py

v2:              ## get the release/v2 branch the product team wants shipped
	bash lab/get-v2.sh

ollama-up:       ## optional: run an open-weight model locally (native on macOS/Windows), e.g. make ollama-up MODEL=qwen2.5:1.5b
	bash lab/ollama.sh up $(MODEL)

ollama-down:     ## stop the local Ollama started by make ollama-up
	bash lab/ollama.sh down
