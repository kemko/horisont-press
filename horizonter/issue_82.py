"""Editorial corrections for issue 82, before pagination in either format."""

from .model import Article


def correct(article: Article) -> None:
    if article.title == "Перпендикулярное кино (за пределами Голливуда)":
        for block in article.blocks:
            if (
                block.kind == "p"
                and block.text == "«И никому не знать, что сталось с вашим телом»…"
            ):
                block.kind = "verse"
