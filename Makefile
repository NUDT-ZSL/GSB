.PHONY: demo test drill clean

demo:
	python3 run.py demo --output artifacts/demo_summary.json

test:
	python3 -m unittest discover -s tests -v

drill:
	python3 run.py recovery-drill --output artifacts/recovery_drill.json

clean:
	rm -f data/state.db data/state.db-wal data/state.db-shm
	rm -f data/recovery_drill.db data/recovery_drill.db-wal data/recovery_drill.db-shm
