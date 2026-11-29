.PHONY: demo test gui analyze

demo:
	python3 main.py demo

test:
	python3 -m unittest discover -v

gui:
	python3 main.py gui

analyze:
	python3 main.py analyze artifacts/guide_project_v1.json

