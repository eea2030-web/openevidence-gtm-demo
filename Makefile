VENV   := .venv
PYTHON := $(VENV)/bin/python

.PHONY: supabase-load supabase-verify install

## Verify connection then load clusters into Supabase
supabase-load:
	@bash scripts/run_supabase_load.sh

## Verify Supabase connection only (no data writes)
supabase-verify:
	@source $(VENV)/bin/activate && $(PYTHON) scripts/verify_supabase.py

## Install / sync Python dependencies into .venv
install:
	@$(VENV)/bin/pip install -q -r requirements.txt
	@echo "Dependencies installed."
