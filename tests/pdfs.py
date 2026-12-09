"""PDF в data/ в репозиторий не входят (в CI их нет). Тесты на реальных документах идут, только если
по пути лежит настоящий PDF; пустышка или указатель Git LFS считаются отсутствующим файлом."""
import os


def real_pdf(path: str) -> bool:
    if not os.path.isfile(path):
        return False
    with open(path, "rb") as f:
        return f.read(5) == b"%PDF-"
