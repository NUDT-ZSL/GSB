.PHONY: demo test clean

demo:
	python3 archive_kernel.py demo

test:
	python3 -m unittest discover -v

clean:
	python3 -c "import shutil; shutil.rmtree('out', ignore_errors=True)"
