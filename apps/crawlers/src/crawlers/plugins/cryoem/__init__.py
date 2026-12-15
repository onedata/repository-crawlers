"""
Cryo-EM crawler backed by EMPIAR for the CryoEM Spain use case.

Scipion workflow defaults, gain-orientation parsing, and file-selection rules
are based on `Harvesting_EMPIAR.py`, a reference script supplied by the CryoEM
Spain use-case owners. The script is not distributed with this repository. The
crawler preserves its scientific assumptions where practical while applying
stricter dataset validation and repository-specific error handling.

General EMPIAR metadata mapping was informed by the EOSC Data Commons
metadata-crawlers harvester:
https://github.com/EOSC-Data-Commons/metadata-crawlers/blob/master/harvester/harvester_empiar.py
"""
