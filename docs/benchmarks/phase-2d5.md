# Phase 2D.5: backup and endurance

Measured on 2026-12-28 on a machine with 4 cores and 16 GB, in a cloud container that others may share. PostgreSQL 17.12 with
the defaults of its image.

## Backup

`uv run python tests/benchmarks/backup.py` fills a database with 100,001 finished runs, saves it with the
[script](../architecture/backup-restoration.md) and restores it into another, empty server.

| | |
| --- | --- |
| Rows | 100,001 runs, 1,100,011 steps, attempts and outputs each, 2,400,024 events |
| Size of the database | 1,111 MB |
| Backup with checksums of all tables | **17.9 s**, of it `pg_dump` 15.0 s |
| Size of the file | 130.1 MiB |
| Check of the file | 0.3 s |
| Restoration, and comparison of every table | **67.2 s** |

One measurement, without other load. A larger database takes longer about in proportion, which wasn't measured.
