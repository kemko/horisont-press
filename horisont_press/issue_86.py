"""Editorial corrections for issue 86, before pagination in either format."""

from .model import Article, Block, Run

CAPTION_STARTS = (
    "Поступил до 1920-х годов",
    "Поступил до 1914 года",
    "Сборы Н. А. Соболевской",
    "В приведённом в каталоге описании",
)


def correct(article: Article) -> None:
    blocks = article.blocks
    if article.title == "Концерт для сказки с оркестром":
        if blocks and blocks[0].kind == "verse" and blocks[0].text.endswith("Ю. Мориц"):
            blocks[0].kind = "epigraph"
    elif article.title == "Крокодилы в Приамурье":
        grouped = []
        for block in blocks:
            if (
                grouped
                and grouped[-1].images
                and block.kind == "p"
                and block.text.startswith(CAPTION_STARTS)
            ):
                grouped[-1].runs.extend([Run("\n"), *block.runs])
            else:
                grouped.append(block)
        article.blocks = grouped
    elif article.title == "По заветам Ильича":
        for i, block in enumerate(blocks):
            if block.images and block.text.startswith(
                "Невозможно подробно рассмотреть рисунок марки"
            ):
                blocks.insert(i + 1, Block("p", block.runs))
                block.runs = []
                break
