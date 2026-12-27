test:
	ruff check
	mypy
	pytest

# Compare ibflex against IB's published Flex Query reference (needs network):
# prints a diff of the gaps found against the known ones in the baseline.
audit:
	gaps=$$(python scripts/audit_spec.py) && echo "$$gaps" | diff -u scripts/audit_baseline.txt -

# Record the current gaps as the baseline, after fixing or accepting them.
audit-baseline:
	gaps=$$(python scripts/audit_spec.py) && echo "$$gaps" > scripts/audit_baseline.txt

clean:
	find -regex '.*\.pyc' -exec rm {} \;
	find -regex '.*~' -exec rm {} \;
	rm -rf MANIFEST dist build *.egg-info

install:
	pip install -e ".[web]"

uninstall:
	pip uninstall -y ibflex

.PHONY:	test audit audit-baseline clean install uninstall
