import pytest

from server.common.exception import BusinessError
from server.common.file_validation import check_file_size
from services.constants import MAX_PARSE_FILE_SIZE_MB


@pytest.mark.parametrize("size_mb", [20, 20.01, 100])
def test_file_size_within_business_limit(size_mb):
    file_info = {
        "id": "file-1",
        "filename": "demo.pdf",
        "bytes": size_mb * 1000 * 1000,
    }

    assert check_file_size(file_info, max_size_mb=MAX_PARSE_FILE_SIZE_MB) == pytest.approx(size_mb)


def test_file_size_above_business_limit_fails_fast():
    file_info = {
        "id": "file-1",
        "filename": "demo.pdf",
        "bytes": 100.01 * 1000 * 1000,
    }

    with pytest.raises(BusinessError, match="100MB"):
        check_file_size(file_info, max_size_mb=MAX_PARSE_FILE_SIZE_MB)
