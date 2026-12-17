export COPILOT_DATA_DIR ?= $(CURDIR)/data
export DAGSTER_HOME ?= $(CURDIR)/.dagster

.PHONY: install demo test lint dbt ui daily app

install:
	pip install -e ".[dev,app,pipeline]"

demo:            ## fictional portfolio through the real parsers, then the warehouse
	copilot synthetic
	cd dbt && dbt build --profiles-dir .

test:
	pytest -q

lint:
	ruff check .

app:             ## the dashboard (builds the demo portfolio on first run)
	streamlit run app/streamlit_app.py

ui:              ## Dagster UI with lineage, schedules and the inbox sensor
	mkdir -p $(DAGSTER_HOME) && cd dbt && dbt parse --profiles-dir . -q
	dagster dev -m orchestration.definitions

daily:           ## the same job the scheduler runs on weekdays
	mkdir -p $(DAGSTER_HOME) && cd dbt && dbt parse --profiles-dir . -q
	dagster job execute -m orchestration.definitions -j daily_public_job
