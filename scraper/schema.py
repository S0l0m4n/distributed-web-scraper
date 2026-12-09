"""The shape of a cleaned document, checked by Pydantic before it's saved.

Pydantic checks real data against these class definitions and raises a
ValidationError naming each field that doesn't fit, like checking a received
packet against its struct definition and range limits before using it.
"""
import hashlib
import json
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field, model_validator

Text = Annotated[str, Field(min_length=1)]  # a string that isn't empty
Minutes = Annotated[int, Field(ge=0)]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")  # an unknown field is an error, not ignored


# --- content blocks (made by scraper/clean.py) ---

class Heading(Strict):
    type: Literal["heading"]
    level: int = Field(ge=1, le=6)
    text: Text


class Paragraph(Strict):
    type: Literal["paragraph"]
    text: Text


class ListBlock(Strict):
    type: Literal["list"]
    ordered: bool
    items: list[Text] = Field(min_length=1)


class Table(Strict):
    type: Literal["table"]
    header: list[str] | None = None  # the column names; None if the table has none
    rows: list[list[str]] = Field(min_length=1)


class Image(Strict):
    type: Literal["image"]
    alt: str  # may be empty: not every image has alt text
    src: Text


# "type" says which of the five shapes a block must have.
Block = Annotated[Heading | Paragraph | ListBlock | Table | Image, Field(discriminator="type")]


# --- recipe fields: one shape for every site ---

class Recipe(Strict):
    ingredients: list[Text] = Field(min_length=1)  # required: no ingredients, no recipe
    steps: list[Text] = []                         # the method, one step per item; may be empty
    servings: str | None = None                    # text: "4", "8-10", "1 loaf"
    prep_min: Minutes | None = None
    cook_min: Minutes | None = None
    total_min: Minutes | None = None
    category: str | None = None
    cuisine: str | None = None
    tags: list[str] = []
    image_url: str | None = None
    extra: dict[str, str] = {}                     # anything only one site has


class Link(Strict):
    """One link in the content area: where it goes, and the words you click on."""
    url: Text
    text: str  # may be empty: an image link without alt text


class Document(Strict):
    """One page's cleaned content. Its id and version number are given when it's
    saved, by the database.

    doc_type: "recipe", or "reference" for a page about an ingredient or a technique
    (Wikibooks' Cookbook:Flour). A reference has no recipe fields: recipe is None."""
    url: Text
    site: Text
    title: Text
    doc_type: Literal["recipe", "reference"] = "recipe"
    blocks: list[Block] = Field(min_length=1)
    recipe: Recipe | None  # None for a reference only
    links: list[Link]  # in page order, repeats kept
    scraped_at: datetime

    @model_validator(mode="after")
    def recipe_matches_doc_type(self):
        """A recipe needs its recipe fields; a reference has none."""
        if self.doc_type == "recipe" and self.recipe is None:
            raise ValueError("a recipe document needs recipe fields")
        if self.doc_type == "reference" and self.recipe is not None:
            raise ValueError("a reference document has no recipe fields")
        return self

    @computed_field
    @property
    def content_hash(self) -> str:
        """SHA-256 of the content: title, blocks, recipe fields and links. Not the URL
        or the scrape time, so the same content always gives the same hash. Not doc_type
        either: it's derived from the page, and a recipe's hash must match versions
        stored before the field existed."""
        content = {"title": self.title,
                   "blocks": [b.model_dump() for b in self.blocks],
                   "recipe": None if self.recipe is None else self.recipe.model_dump(),
                   "links": [link.model_dump() for link in self.links]}
        text = json.dumps(content, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(text.encode("utf-8")).hexdigest()
