import io
import zipfile

import pytest
import requests

from ritis_client import ConnectionFailedError, ExportResult, RitisError


def test_data_frames_keep_codes_as_text(export_zip):
    with ExportResult(io.BytesIO(export_zip)) as result:
        assert result.to_dataframe()["speed"].tolist() == [55.5]
        assert result.segments_dataframe()["zip"].tolist() == ["01234"]


def test_save_writes_the_original_bytes_and_keeps_the_result_usable(export_zip, tmp_path):
    with ExportResult(io.BytesIO(export_zip)) as result:
        next(result.readings())
        path = result.save(tmp_path / "export.zip")
        assert path.read_bytes() == export_zip
        assert len(list(result.readings())) == 1


def test_a_damaged_zip_raises():
    with pytest.raises(RitisError, match="valid zip"):
        ExportResult(io.BytesIO(b"not a zip"))


def test_a_titled_export_still_finds_the_readings():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("I95N/I95N.csv", "xd_id,speed\n1,2\n")
        archive.writestr("I95N/XD_Identification.csv", "xd,road\n1,I-95\n")
    with ExportResult(buffer) as result:
        assert list(result.readings()) == [{"xd_id": "1", "speed": "2"}]


def test_a_missing_file_raises():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("Readings.csv", "tmc_code,speed\n")
    with pytest.raises(RitisError, match="segment metadata"):
        ExportResult(buffer).segments()


def test_an_interrupted_download_raises_without_the_key(ritis, client, monkeypatch):
    def broken(*_args, **_kwargs):
        raise requests.exceptions.ChunkedEncodingError("https://host/?key=secret+key/42")
        yield

    monkeypatch.setattr(requests.Response, "iter_content", broken)
    ritis.reply(b"zip")
    with pytest.raises(ConnectionFailedError) as caught:
        client.export_results("some-uuid")
    assert "secret" not in str(caught.value)
    assert caught.value.__context__ is None


@pytest.mark.parametrize("frame", [False, True])
def test_corrupt_readings_raise_a_library_error(export_zip, frame):
    damaged = export_zip.replace(b"55.5", b"66.6")
    with ExportResult(io.BytesIO(damaged)) as result, pytest.raises(RitisError, match="damaged"):
        if frame:
            result.to_dataframe()
        else:
            list(result.readings())
