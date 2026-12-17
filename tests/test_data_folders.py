"""Tests stay out of live data (REVIEW R13)."""
from cc import config


def test_data_folder_follows_the_database_not_the_repo(conn, tmp_path):
    assert config.data_dir() == tmp_path and config.data_dir() != config.ROOT / "data"
