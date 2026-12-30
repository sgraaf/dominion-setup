"""Generate a complete Dominion game setup.

``generate_game`` is the entry point: it runs the numbered setup steps in turn.
The rest of the module has a section for each step, holding the rules
(constants, patterns and tables) that step applies.
"""

from __future__ import annotations

import random
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING
from urllib.parse import parse_qsl

from .models import (
    MATERIAL_ORDER,
    Board,
    Card,
    CardCost,
    CardDatabase,
    CardSet,
    CardSetEdition,
    CardType,
    Game,
    KingdomRequirement,
    KingdomSortOrder,
    Material,
    Pile,
    PileMark,
    PileMarkKind,
    SetupInstruction,
    slugify,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable


class SetupGenerationError(ValueError):
    """The selected sets cannot produce a valid game setup.

    Raised for problems with the inputs (e.g. too few Kingdom cards, or no
    eligible card for a Bane pile), as opposed to bugs or bad card data.
    Subclasses ``ValueError`` for backwards compatibility.
    """


def generate_game(  # noqa: PLR0913
    db: CardDatabase,
    *,
    sets_editions: set[tuple[CardSet, CardSetEdition]] | None = None,
    sort_order: KingdomSortOrder = KingdomSortOrder.COST,
    use_colony: bool | None = None,
    use_shelters: bool | None = None,
    max_landscapes: int = 2,
    requirements: Iterable[KingdomRequirement] = (),
    include: Iterable[str] = (),
    exclude: Iterable[str] = (),
    promos: Iterable[str] = (),
    black_market_size: int = 15,
    board: Board | None = None,
    swaps: Iterable[tuple[str, str | None]] = (),
    players: int | None = None,
    rng: random.Random | None = None,
) -> Game:
    """Generate a complete, rules-accurate Dominion game setup.

    For a given *rng* seed (and *swaps*), the result is the same in every
    process. A complete *board* (e.g. the ``board`` of a game) gives the same
    game for any seed.

    Args:
        db: The loaded card database.
        sets_editions: Which sets and editions to draw kingdom cards from.
            Defaults to all sets and editions in the database.
        sort_order: How to sort the kingdom piles in the output.
            Defaults to ``KingdomSortOrder.COST``.
        use_colony: Force Platinum/Colony on or off. ``None`` uses the
            standard random determination based on Prosperity cards.
        use_shelters: Force Shelters on or off. ``None`` uses the standard
            random determination based on Dark Ages cards.
        max_landscapes: Maximum number of landscapes to include. Defaults to 2.
        requirements: Effects (e.g. ``KingdomRequirement.BUYS``) that at least
            one of the 10 Kingdom cards must provide. Defaults to none.
        include: Names of Kingdom cards and Landscapes that must be in the
            game, from any set. Defaults to none.
        exclude: Names of Kingdom cards and Landscapes that must not be drawn.
            Defaults to none.
        promos: Names of Promo cards to draw from, without the rest of the
            Promo set, also when *sets_editions* is ``None``. Has no effect on
            the draw if *sets_editions* includes the Promo set, but the names
            are still checked. Defaults to none.
        black_market_size: How many unused Kingdom cards to deal into the
            Black Market deck, if Black Market is in use. Defaults to 15.
        board: The choices to set the game up with. Its Kingdom cards and
            Landscapes are included like the *include*d cards (also past
            *max_landscapes*), so fewer than 10 Kingdom cards are filled up.
            They are included even if *exclude*d, as *exclude* only keeps cards
            from being drawn. Its other choices are used where they apply (e.g. the Bane if Young
            Witch is in use), and those it leaves out are drawn. Its Black
            Market deck is used as it is, and its Colony and Shelters, if not
            ``None``, override *use_colony* and *use_shelters*. Defaults to
            ``None``, which draws every choice.
        swaps: ``(card, replacement)`` pairs, each swapping a Kingdom card,
            extra pile (e.g. the Bane), Landscape, Ally or Prophecy of the
            game, in order. The replacement (from any set) takes the card's
            place, or if it is ``None``, a card is drawn in its place. Everything that does not
            depend on the swapped card stays the same, and the swapped card is
            not drawn again. Nor are the extra piles and Black Market cards of
            the game before the swap, even if they are no longer in use. If no
            Kingdom card is available for a random swap, an eligible Black
            Market deck card is drawn instead. A replacement is included like
            the *include*d cards, so it must not be *exclude*d, and the Kingdom
            must still meet the *requirements*. Defaults to none.
        players: The number of players (2 to 6), to work out how many cards
            go in each pile. Defaults to ``None``, which leaves the pile sizes
            unknown.
        rng: The random number generator to draw with, e.g.
            ``random.Random(42)`` to reproduce a game. Defaults to a new,
            unseeded one, so the global ``random`` state is never changed.

    Returns:
        A Game object with selected Kingdom piles and basic supply.

    Raises:
        SetupGenerationError: If the selected sets cannot produce a valid
            setup, the *board* cannot be set up (e.g. it has a card twice), or
            a swap is not possible.
    """
    if players is not None and not MIN_PLAYERS <= players <= MAX_PLAYERS:
        msg = f"Dominion is for {MIN_PLAYERS} to {MAX_PLAYERS} players, not {players}"
        raise SetupGenerationError(msg)
    if rng is None:
        rng = random.Random()
    if board is None:
        board = EMPTY_BOARD
    _check_board(board)
    # a given Black Market deck is used as it is, and a swap that takes a card
    # out of it tops it up to its size again
    if board.black_market_deck:
        black_market_size = len(board.black_market_deck)
    # lists, as each swap sets the game up again with them
    requirements = list(requirements)
    exclude = list(exclude)
    promos = list(promos)

    def set_up(  # noqa: PLR0913
        given: Board,
        *,
        include: Iterable[str] = (),
        exclude: Iterable[str],
        max_landscapes: int,
        min_landscapes: int = 0,
        allow_black_market_fallback: bool = False,
    ) -> Game:
        return _set_up(
            db,
            given,
            sets_editions=sets_editions,
            sort_order=sort_order,
            max_landscapes=max_landscapes,
            min_landscapes=min_landscapes,
            requirements=requirements,
            include=include,
            exclude=exclude,
            promos=promos,
            black_market_size=black_market_size,
            players=players,
            rng=rng,
            allow_black_market_fallback=allow_black_market_fallback,
        )

    game = set_up(
        replace(
            board,
            use_colony=use_colony if board.use_colony is None else board.use_colony,
            use_shelters=(
                use_shelters if board.use_shelters is None else board.use_shelters
            ),
        ),
        include=include,
        exclude=exclude,
        max_landscapes=max(max_landscapes, len(board.landscapes)),
    )

    # swap each card, and set the game up again with the choices that do not
    # depend on it. The swapped-out cards are not drawn again, unless picked.
    swapped_out: list[str] = []
    for card_name, replacement_name in swaps:
        card = _swappable_card_by_name(db, card_name)
        replacement = None
        if replacement_name is not None:
            replacement = _swappable_card_by_name(db, replacement_name)
            if replacement_name in exclude:
                msg = f"{replacement_name!r} is excluded"
                raise SetupGenerationError(msg)
        # the number of Landscapes stays the same
        landscape_count = len(game.board.landscapes)
        board = _swap(game.board, card, replacement)
        swapped_out = [name for name in swapped_out if name != replacement_name]
        swapped_out.append(card_name)
        game = set_up(
            board,
            exclude=[*exclude, *swapped_out],
            max_landscapes=landscape_count,
            min_landscapes=landscape_count,
            allow_black_market_fallback=replacement is None,
        )
    return game


def _set_up(  # noqa: PLR0913
    db: CardDatabase,
    given: Board,
    *,
    sets_editions: set[tuple[CardSet, CardSetEdition]] | None,
    sort_order: KingdomSortOrder,
    max_landscapes: int,
    min_landscapes: int,
    requirements: Iterable[KingdomRequirement],
    include: Iterable[str],
    exclude: Iterable[str],
    promos: Iterable[str],
    black_market_size: int,
    players: int | None,
    rng: random.Random,
    allow_black_market_fallback: bool = False,
) -> Game:
    """Set up a game, with the *given* choices where they still apply.

    The game's ``board`` holds the choices it was set up with. The given Kingdom
    cards and Landscapes are included before the *include*d cards, even if
    *exclude*d, and the given extra piles and Black Market cards are never drawn
    into the Kingdom, unless a random swap has no other Kingdom card available.
    """
    # NOTE: the steps below consume *rng* in a fixed order, so reordering them
    # changes which game a given seed produces.
    given_names = [card.name for card in (*given.kingdom_cards, *given.landscapes)]
    include = [*given_names, *include]
    # an excluded Ally or Prophecy is only kept from being drawn
    excluded_landscape_names = {
        name for name in exclude if _is_ally_or_prophecy(db.card_name_to_card.get(name))
    }
    exclude = [
        # *exclude* keeps cards from being drawn, not the given ones out of the game
        name
        for name in exclude
        if name not in given_names and name not in excluded_landscape_names
    ]
    sets_editions, exclude = _restrict_promos(
        db,
        promos,
        sets_editions=sets_editions,
        include=include,
        exclude=exclude,
    )
    black_market_fallback = (
        [
            card
            for card in given.black_market_deck
            if card.name not in exclude and _is_in_selected_sets(card, sets_editions)
        ]
        if allow_black_market_fallback
        else None
    )
    exclude = [
        *exclude,
        *(
            card.name
            for card in (*given.extra_piles.values(), *given.black_market_deck)
        ),
    ]

    # 1. Kingdom: 10 Kingdom piles that meet the *requirements*, and
    # *min_landscapes* to *max_landscapes* Landscapes, with the *include*d cards
    # and without the *exclude*d ones
    kingdom_cards, landscapes, unused_kingdom_cards = _draw_kingdom(
        db,
        sets_editions=sets_editions,
        max_landscapes=max_landscapes,
        min_landscapes=min_landscapes,
        requirements=requirements,
        include=include,
        exclude=exclude,
        rng=rng,
        black_market_fallback=black_market_fallback,
    )
    if black_market_fallback is not None:
        given = replace(
            given,
            black_market_deck=tuple(
                card for card in given.black_market_deck if card not in kingdom_cards
            ),
        )

    # 2. Extra Kingdom piles (Bane, Ferryman, …), the Prophecy and the Black
    # Market deck
    chosen_extra_piles, dealt_prophecy, black_market_deck = _choose_extra_piles(
        db,
        kingdom_cards,
        landscapes,
        unused_kingdom_cards,
        black_market_size=black_market_size,
        excluded_names=excluded_landscape_names,
        given=given,
        rng=rng,
    )
    drawn_kingdom_cards = tuple(kingdom_cards)
    kingdom_cards += [card for rule, card in chosen_extra_piles if rule.in_supply]
    set_aside_cards = [card for rule, card in chosen_extra_piles if not rule.in_supply]
    single_set_aside_cards = {
        card for rule, card in chosen_extra_piles if rule.is_single_card
    }

    # cards set aside for Ferryman, Way of the Mouse and Riverboat, and those in
    # the Black Market deck, can still be gained or played, so they trigger
    # setup just like Supply Kingdom cards
    cards_in_use = [*kingdom_cards, *set_aside_cards, *black_market_deck]

    # 3. Cards dealt out for specific cards in use
    dealt_boons = _choose_druid_boons(db, cards_in_use, given=given, rng=rng)
    dealt_ally = _choose_ally(
        db,
        cards_in_use,
        excluded_names=excluded_landscape_names,
        given=given,
        rng=rng,
    )
    trait_marks = _choose_trait_piles(kingdom_cards, landscapes, given=given, rng=rng)

    # 4. Non-Supply piles
    non_supply_cards = [
        *set_aside_cards,
        *_companion_cards(db, cards_in_use, landscapes),
    ]

    # 5. Basic Supply piles, then the Heirlooms that go with them
    basic_cards = _basic_cards(
        db,
        kingdom_cards,
        cards_in_use,
        use_colony=given.use_colony,
        use_shelters=given.use_shelters,
        rng=rng,
    )
    heirlooms = sorted(_heirlooms(db, cards_in_use), key=sort_order.sort_key)
    basic_cards += heirlooms

    # 6. Obelisk
    obelisk_marks = _choose_obelisk_pile(
        kingdom_cards,
        landscapes,
        given=given,
        rng=rng,
    )

    # 7. Materials (mats & tokens)
    materials = sorted(
        _materials([*cards_in_use, *landscapes]),
        key=MATERIAL_ORDER.__getitem__,
    )

    # 8. Setup instructions
    setup_instructions = _setup_instructions(
        [*cards_in_use, *landscapes, *basic_cards],
        heirlooms,
        sort_order,
        players=players,
    )

    # collect each pile's marks (Bane, Trait, Obelisk, …)
    extra_pile_marks = [
        (card, PileMark(rule.mark)) for rule, card in chosen_extra_piles
    ]
    marks: dict[Card, list[PileMark]] = defaultdict(list)
    for card, mark in [*extra_pile_marks, *trait_marks, *obelisk_marks]:
        marks[card].append(mark)

    def pile(card: Card) -> Pile:
        """Return the Pile of *card*, with its marks and (9.) its size."""
        if players is None:
            size = None
        elif card in single_set_aside_cards:
            size = 1
        else:
            size = _pile_size(card, players=players, heirloom_count=len(heirlooms))
        return Pile(card=card, marks=tuple(marks[card]), size=size)

    trait_piles: dict[Card, Card] = {}
    for card, mark in trait_marks:
        assert mark.trait is not None  # guaranteed by PileMark
        trait_piles[mark.trait] = card
    basic_card_names = {card.name for card in basic_cards}
    board = Board(
        kingdom_cards=drawn_kingdom_cards,
        landscapes=tuple(landscapes),
        extra_piles={rule.mark: card for rule, card in chosen_extra_piles},
        traits=trait_piles,
        obelisk=next((card for card, _mark in obelisk_marks), None),
        ally=dealt_ally,
        prophecy=dealt_prophecy,
        druid_boons=tuple(dealt_boons),
        black_market_deck=tuple(black_market_deck),
        use_colony="Colony" in basic_card_names,
        use_shelters="Shelters" in basic_card_names,
    )

    return Game(
        basic_piles=[pile(card) for card in basic_cards],
        kingdom_piles=[
            pile(card) for card in sorted(kingdom_cards, key=sort_order.sort_key)
        ],
        non_supply_piles=[pile(card) for card in non_supply_cards],
        landscapes=sorted(landscapes, key=sort_order.sort_key),
        ally=dealt_ally,
        prophecy=dealt_prophecy,
        druid_boons=dealt_boons,
        black_market_deck=sorted(black_market_deck, key=sort_order.sort_key),
        materials=materials,
        setup_instructions=setup_instructions,
        players=players,
        board=board,
    )


# ── Board & swaps ────────────────────────────────────────────────────────────

EMPTY_BOARD = Board()


def _check_board(board: Board) -> None:  # noqa: C901, PLR0912
    """Raise ``SetupGenerationError`` if *board* cannot be set up."""
    if len(board.kingdom_cards) > KINGDOM_PILE_COUNT:
        msg = f"{len(board.kingdom_cards)} Kingdom cards on the Board: the Kingdom has {KINGDOM_PILE_COUNT}"
        raise SetupGenerationError(msg)
    placed_cards = Counter(
        (
            *board.kingdom_cards,
            *board.landscapes,
            *board.extra_piles.values(),
            *board.black_market_deck,
            *board.druid_boons,
        ),
    )
    for card, count in placed_cards.items():
        if count > 1:
            msg = f"{card.name!r} is on the Board twice"
            raise SetupGenerationError(msg)

    # the cards in each place, and what they must be
    places: list[tuple[Iterable[Card | None], str, Callable[[Card], bool]]] = [
        (
            (
                *board.kingdom_cards,
                *board.extra_piles.values(),
                *board.black_market_deck,
                *board.traits.values(),
                board.obelisk,
            ),
            "a Kingdom card",
            lambda card: card.is_kingdom,
        ),
        (
            board.landscapes,
            "a Landscape",
            lambda card: is_selectable(card) and not card.is_kingdom,
        ),
        (board.traits, "a Trait", lambda card: CardType.TRAIT in card.types),
        ((board.ally,), "an Ally", lambda card: CardType.ALLY in card.types),
        ((board.prophecy,), "a Prophecy", lambda card: CardType.PROPHECY in card.types),
        (board.druid_boons, "a Boon", lambda card: CardType.BOON in card.types),
    ]
    for cards, kind, is_kind in places:
        for card in cards:
            if card is not None and not is_kind(card):
                msg = f"{card.name!r} is not {kind}"
                raise SetupGenerationError(msg)

    extra_pile_rules = {rule.mark: rule for rule in EXTRA_PILE_RULES}
    for mark, card in board.extra_piles.items():
        if (rule := extra_pile_rules.get(mark)) is None:
            msg = f"{mark} is not an extra pile"
            raise SetupGenerationError(msg)
        if not rule.is_eligible(card):
            msg = f"{card.name!r} is not eligible for {rule.mark} ({rule.requirement})"
            raise SetupGenerationError(msg)
    for trait, pile in board.traits.items():
        if not {CardType.ACTION, CardType.TREASURE} & set(pile.types):
            msg = f"{trait.name!r} is on {pile.name!r}, which is not an Action or Treasure"
            raise SetupGenerationError(msg)
    for pile, count in Counter(board.traits.values()).items():
        if count > 1:
            msg = (
                f"{pile.name!r} has {count} Traits: each Trait goes on a different pile"
            )
            raise SetupGenerationError(msg)
    if board.obelisk is not None and CardType.ACTION not in board.obelisk.types:
        msg = f"'Obelisk' is on {board.obelisk.name!r}, which is not an Action"
        raise SetupGenerationError(msg)
    if board.druid_boons and len(board.druid_boons) != DRUID_BOON_COUNT:
        msg = f"Druid needs {DRUID_BOON_COUNT} Boons, not {len(board.druid_boons)}"
        raise SetupGenerationError(msg)


def read_board_code(db: CardDatabase, code: str) -> tuple[Board, int | None]:  # noqa: C901
    """Read a Board code (see ``Board.to_code``), and the number of players in it.

    The *code* can also be a whole link, whose query string is read. Its cards
    can be written as slugs, as full names in any case, or by their old names
    (see ``CardDatabase.find_card``), and unknown keys are ignored. Colony and
    Shelters are off unless the code turns them on.
    Whether the Board can be set up is checked by ``generate_game``.

    Raises:
        SetupGenerationError: If the *code* names an unknown card, or has a
            value that cannot be read (e.g. ``players=many``).
    """
    # the query string of a link, or the code itself
    query = code.rpartition("?")[2].partition("#")[0]
    params = dict(parse_qsl(query))

    def card(name: str) -> Card:
        if (found := db.find_card(name)) is None:
            msg = f"Card {name!r} not found"
            raise SetupGenerationError(msg)
        return found

    def names(key: str) -> list[str]:
        """Return the names in the list of *key*, without blanks."""
        return [name for name in params.get(key, "").split(",") if name.strip()]

    def cards(key: str) -> tuple[Card, ...]:
        return tuple(map(card, names(key)))

    def optional_card(key: str) -> Card | None:
        return card(params[key]) if key in params else None

    def is_on(key: str) -> bool:
        value = params.get(key, "off")
        if value.lower() not in {"on", "off"}:
            msg = f"{key!r} must be 'on' or 'off', not {value!r}"
            raise SetupGenerationError(msg)
        return value.lower() == "on"

    players = None
    if "players" in params:
        try:
            players = int(params["players"])
        except ValueError:
            msg = f"{params['players']!r} is not a number of players"
            raise SetupGenerationError(msg) from None

    traits: dict[Card, Card] = {}
    for item in names("traits"):
        trait_name, separator, pile_name = item.partition(":")
        if not separator:
            msg = f"{item!r} is not a Trait and its pile, like 'cheap:village'"
            raise SetupGenerationError(msg)
        traits[card(trait_name)] = card(pile_name)

    board = Board(
        kingdom_cards=cards("kingdom"),
        landscapes=cards("landscapes"),
        extra_piles={
            mark: card(params[key])
            for mark in PileMarkKind
            if mark.is_extra_pile and (key := slugify(mark)) in params
        },
        traits=traits,
        obelisk=optional_card("obelisk"),
        ally=optional_card("ally"),
        prophecy=optional_card("prophecy"),
        druid_boons=cards("boons"),
        black_market_deck=cards("black-market"),
        use_colony=is_on("colony"),
        use_shelters=is_on("shelters"),
    )
    return board, players


def _swappable_cards(board: Board) -> tuple[Card, ...]:
    """Return the Kingdom cards, extra piles, Landscapes, Ally and Prophecy, which a swap can swap."""
    return (
        *board.kingdom_cards,
        *board.extra_piles.values(),
        *board.landscapes,
        *(card for card in (board.ally, board.prophecy) if card is not None),
    )


def _swap(board: Board, card: Card, replacement: Card | None) -> Board:
    """Return the *board* with *card* swapped for *replacement*, or left to draw.

    *card* is a Kingdom card, extra pile, Landscape, Ally or Prophecy of the
    *board*, and a *replacement* from the Black Market deck leaves it. (A Trait
    or Obelisk on the pile of *card* is drawn again, as ``_set_up`` only uses
    given piles that are in the Kingdom.)
    """
    swappable_cards = _swappable_cards(board)
    if card not in swappable_cards:
        msg = (
            f"{card.name!r} is not a Kingdom card, extra pile, Landscape, Ally or"
            " Prophecy of the game"
        )
        raise SetupGenerationError(msg)
    if replacement in swappable_cards:
        msg = f"{replacement.name!r} is already in the game"
        raise SetupGenerationError(msg)

    extra_piles = dict(board.extra_piles)
    for mark, pile in board.extra_piles.items():
        if pile == card:
            del extra_piles[mark]
            if replacement is not None:
                extra_piles[mark] = replacement
    swapped = replace(
        board,
        kingdom_cards=_replaced(board.kingdom_cards, card, replacement),
        landscapes=_replaced(board.landscapes, card, replacement),
        ally=replacement if board.ally == card else board.ally,
        prophecy=replacement if board.prophecy == card else board.prophecy,
        extra_piles=extra_piles,
        black_market_deck=tuple(
            bm_card for bm_card in board.black_market_deck if bm_card != replacement
        ),
    )
    # e.g. a Kingdom card in the place of a Landscape, or a Bane that isn't eligible
    _check_board(swapped)
    return swapped


def _replaced(
    cards: tuple[Card, ...],
    card: Card,
    replacement: Card | None,
) -> tuple[Card, ...]:
    """Return *cards* with *replacement* in the place of *card*, or without *card*."""
    if replacement is None:
        return tuple(other for other in cards if other != card)
    return tuple(replacement if other == card else other for other in cards)


# ── 1. Kingdom ───────────────────────────────────────────────────────────────

KINGDOM_PILE_COUNT = 10

# Landscape card types eligible for selection during kingdom generation.
SELECTABLE_LANDSCAPE_TYPES: frozenset[CardType] = frozenset(
    {
        CardType.EVENT,
        CardType.LANDMARK,
        CardType.PROJECT,
        CardType.WAY,
        CardType.TRAIT,
    },
)

PLUS_ACTIONS_PATTERN = re.compile(r"\+\d+ Actions?\b")
PLUS_CARDS_PATTERN = re.compile(r"\+\d+ Cards?\b")
PLUS_BUY_PATTERN = re.compile(r"\+\d+ Buys?\b")
# telling you to trash a card other than this one: "trash this or a card from
# your hand" (Raze) counts, "trash this" (Feast), "the trash" (Rogue) and "they
# trash" (Saboteur) do not
TRASHING_PATTERN = re.compile(r"(?<!the )(?<![Tt]hey )\b[Tt]rash (?!this\b(?! or\b))")


def _restrict_promos(
    db: CardDatabase,
    promos: Iterable[str],
    *,
    sets_editions: set[tuple[CardSet, CardSetEdition]] | None,
    include: Iterable[str],
    exclude: Iterable[str],
) -> tuple[set[tuple[CardSet, CardSetEdition]] | None, Iterable[str]]:
    """Return *sets_editions* and *exclude* that draw from the given *promos* only.

    The Promo set is added to *sets_editions*, and the other Promos (except the
    *include*d ones) to *exclude*, unless *sets_editions* includes the Promo set.
    """
    promos = list(promos)
    if not promos:
        return sets_editions, exclude
    promo_names = {
        card.name
        for card in (*db.kingdom_cards.values(), *db.landscape_cards.values())
        if card.set == CardSet.PROMO
    }
    for name in promos:
        if name not in promo_names:
            msg = f"{name!r} is not a Promo card"
            raise SetupGenerationError(msg)
    promo_set_edition = (CardSet.PROMO, CardSetEdition.FIRST_EDITION)
    if sets_editions is not None and promo_set_edition in sets_editions:
        return sets_editions, exclude
    if sets_editions is not None:  # None is every set, the Promo set included
        sets_editions = {*sets_editions, promo_set_edition}
    return sets_editions, [*exclude, *sorted(promo_names - {*promos, *include})]


def _instructions_match(pattern: re.Pattern[str]) -> Callable[[Card], bool]:
    """Return a rule that is met by the cards whose instructions match *pattern*."""
    return lambda card: bool(pattern.search(card.instructions))


# Whether a Kingdom card provides each requirement.
REQUIREMENT_RULES: dict[KingdomRequirement, Callable[[Card], bool]] = {
    KingdomRequirement.ACTIONS: _instructions_match(PLUS_ACTIONS_PATTERN),
    KingdomRequirement.CARDS: _instructions_match(PLUS_CARDS_PATTERN),
    KingdomRequirement.BUYS: _instructions_match(PLUS_BUY_PATTERN),
    KingdomRequirement.ATTACK: lambda card: CardType.ATTACK in card.types,
    KingdomRequirement.REACTION: lambda card: CardType.REACTION in card.types,
    KingdomRequirement.TRASHING: _instructions_match(TRASHING_PATTERN),
}


def is_selectable(card: Card) -> bool:
    """Return whether *card* is a Kingdom card or a selectable Landscape."""
    return card.is_kingdom or bool(SELECTABLE_LANDSCAPE_TYPES & set(card.types))


def _is_in_selected_sets(
    card: Card,
    sets_editions: set[tuple[CardSet, CardSetEdition]] | None,
) -> bool:
    """Return whether *card* belongs to one of the selected sets and editions."""
    return sets_editions is None or any(
        (card.set, edition) in sets_editions for edition in card.editions
    )


def _selectable_card_by_name(db: CardDatabase, name: str) -> Card:
    """Look up the Kingdom card or selectable Landscape called *name*."""
    if (card := db.card_name_to_card.get(name)) is None:
        msg = f"Card {name!r} not found"
        raise SetupGenerationError(msg)
    if not is_selectable(card):
        msg = f"{name!r} is not a Kingdom card or Landscape"
        raise SetupGenerationError(msg)
    return card


def _swappable_card_by_name(db: CardDatabase, name: str) -> Card:
    """Look up the Kingdom card, selectable Landscape, Ally or Prophecy called *name*."""
    card = db.card_name_to_card.get(name)
    if card is not None and _is_ally_or_prophecy(card):
        return card
    return _selectable_card_by_name(db, name)


def _is_ally_or_prophecy(card: Card | None) -> bool:
    """Return whether *card* is an Ally or a Prophecy."""
    return card is not None and bool(
        {CardType.ALLY, CardType.PROPHECY} & set(card.types),
    )


def _selectable_cards_by_name(db: CardDatabase, names: Iterable[str]) -> list[Card]:
    """Look up the Kingdom cards and selectable Landscapes called *names*."""
    # each name once, in order
    return [_selectable_card_by_name(db, name) for name in dict.fromkeys(names)]


def _included_and_excluded_cards(
    db: CardDatabase,
    include: Iterable[str],
    exclude: Iterable[str],
    *,
    max_landscapes: int,
) -> tuple[list[Card], list[Card], list[Card]]:
    """Return the included Kingdom cards, the included Landscapes and the excluded cards."""
    included_cards = _selectable_cards_by_name(db, include)
    excluded_cards = _selectable_cards_by_name(db, exclude)
    for card in included_cards:
        if card in excluded_cards:
            msg = f"{card.name!r} is both included and excluded"
            raise SetupGenerationError(msg)

    kingdom_cards = [card for card in included_cards if card.is_kingdom]
    landscapes = [card for card in included_cards if not card.is_kingdom]
    if len(kingdom_cards) > KINGDOM_PILE_COUNT:
        msg = f"Cannot include {len(kingdom_cards)} Kingdom cards: the Kingdom has {KINGDOM_PILE_COUNT}"
        raise SetupGenerationError(msg)
    if len(landscapes) > max_landscapes:
        msg = (
            f"Cannot include {len(landscapes)} Landscapes with at most {max_landscapes}"
        )
        raise SetupGenerationError(msg)
    return kingdom_cards, landscapes, excluded_cards


def _unmet_requirements(
    requirements: Iterable[KingdomRequirement],
    kingdom_cards: list[Card],
    candidates: list[Card],
) -> set[KingdomRequirement]:
    """Return the *requirements* that the (included) *kingdom_cards* do not meet.

    Raises ``SetupGenerationError`` if the *candidates* cannot meet them in the
    free Kingdom slots.
    """
    unmet_requirements = [
        requirement
        for requirement in requirements
        if not any(REQUIREMENT_RULES[requirement](card) for card in kingdom_cards)
    ]
    for requirement in unmet_requirements:
        is_provider = REQUIREMENT_RULES[requirement]
        if not any(card.is_kingdom and is_provider(card) for card in candidates):
            msg = f"No Kingdom card in the selected sets provides {requirement}"
            raise SetupGenerationError(msg)
    # ``_draw_kingdom`` keeps a free slot for each unmet requirement
    free_slot_count = KINGDOM_PILE_COUNT - len(kingdom_cards)
    if len(unmet_requirements) > free_slot_count:
        msg = f"Only {free_slot_count} free Kingdom slot(s) for {len(unmet_requirements)} requirement(s) the included cards do not meet"
        raise SetupGenerationError(msg)
    return set(unmet_requirements)


def _draw_black_market_fallback(
    kingdom_cards: list[Card],
    candidates: list[Card],
    black_market_fallback: Collection[Card] | None,
    requirements: Iterable[KingdomRequirement],
    rng: random.Random,
) -> list[Card]:
    """Draw at most one eligible Black Market card for a single open Kingdom slot."""
    if len(kingdom_cards) != KINGDOM_PILE_COUNT - 1:
        return []
    if any(card.is_kingdom for card in candidates):
        return []
    if not black_market_fallback:
        return []

    unmet_requirements = {
        requirement
        for requirement in requirements
        if not any(REQUIREMENT_RULES[requirement](card) for card in kingdom_cards)
    }
    eligible = [
        card
        for card in black_market_fallback
        if all(
            REQUIREMENT_RULES[requirement](card) for requirement in unmet_requirements
        )
    ]
    if not eligible:
        return []
    return [rng.choice(sorted(eligible, key=KingdomSortOrder.NAME.sort_key))]


def _draw_kingdom(  # noqa: PLR0913
    db: CardDatabase,
    *,
    sets_editions: set[tuple[CardSet, CardSetEdition]] | None,
    max_landscapes: int,
    min_landscapes: int = 0,
    requirements: Iterable[KingdomRequirement] = (),
    include: Iterable[str] = (),
    exclude: Iterable[str] = (),
    rng: random.Random,
    black_market_fallback: Collection[Card] | None = None,
) -> tuple[list[Card], list[Card], list[Card]]:
    """Draw 10 Kingdom cards and *min_landscapes* to *max_landscapes* Landscapes.

    Each of the *requirements* is met by at least one of the Kingdom cards. The
    cards named in *include* (from any set) are always used, and the cards
    named in *exclude* never are.

    Returns the Kingdom cards, the Landscapes, and the unused Kingdom cards in
    random order. If no other Kingdom card is available for one free slot,
    *black_market_fallback* can supply an eligible card.
    """
    # the included cards are drawn before the randomizer deck is shuffled
    kingdom_cards, landscapes, excluded_cards = _included_and_excluded_cards(
        db,
        include,
        exclude,
        max_landscapes=max_landscapes,
    )

    unavailable_cards = {*kingdom_cards, *landscapes, *excluded_cards}
    candidates = [
        card
        for card in (*db.kingdom_cards.values(), *db.landscape_cards.values())
        if is_selectable(card)
        and card not in unavailable_cards
        and _is_in_selected_sets(card, sets_editions)
    ]

    kingdom_candidate_count = sum(card.is_kingdom for card in candidates)
    kingdom_cards += _draw_black_market_fallback(
        kingdom_cards,
        candidates,
        black_market_fallback,
        requirements,
        rng,
    )
    free_slot_count = KINGDOM_PILE_COUNT - len(kingdom_cards)
    if kingdom_candidate_count < free_slot_count:
        msg = f"Not enough kingdom cards: need {free_slot_count}, found {kingdom_candidate_count}"
        raise SetupGenerationError(msg)
    missing_landscape_count = min_landscapes - len(landscapes)
    landscape_candidate_count = len(candidates) - kingdom_candidate_count
    if landscape_candidate_count < missing_landscape_count:
        msg = f"Not enough Landscapes: need {missing_landscape_count}, found {landscape_candidate_count}"
        raise SetupGenerationError(msg)

    unmet_requirements = _unmet_requirements(requirements, kingdom_cards, candidates)

    # shuffle the randomizer deck and draw until there are 10 Kingdom cards,
    # keeping the first *max_landscapes* Landscapes drawn along the way. Sorting
    # first makes the outcome depend only on the *rng* state, never on the
    # order of the database (or of any set it was built from, which varies
    # between processes because string hashing is randomized).
    deck = sorted(candidates, key=KingdomSortOrder.NAME.sort_key)
    rng.shuffle(deck)
    skipped_cards: list[Card] = []

    def spare_slots() -> int:
        """Return the free Kingdom slots beyond one for each unmet requirement."""
        return KINGDOM_PILE_COUNT - len(kingdom_cards) - len(unmet_requirements)

    # keep a free slot for each requirement still unmet, so only a card that
    # meets one can take it. Such cards are never skipped, and skipped cards go
    # back on the deck once there are spare slots again, so the draw completes.
    while len(kingdom_cards) < KINGDOM_PILE_COUNT:
        card = deck.pop()
        if card.is_kingdom:
            met_requirements = {
                requirement
                for requirement in unmet_requirements
                if REQUIREMENT_RULES[requirement](card)
            }
            if met_requirements or spare_slots() > 0:
                kingdom_cards.append(card)
                unmet_requirements -= met_requirements
                # a card that meets several requirements frees kept slots
                if spare_slots() > 0:
                    deck += reversed(skipped_cards)
                    skipped_cards.clear()
            else:
                skipped_cards.append(card)
        elif len(landscapes) < max_landscapes:
            landscapes.append(card)

    # draw on past the 10th Kingdom card until there are *min_landscapes*
    # Landscapes. The Kingdom cards drawn past stay unused.
    missing_landscape_count = min_landscapes - len(landscapes)
    if missing_landscape_count > 0:
        landscapes_left = [card for card in reversed(deck) if not card.is_kingdom]
        landscapes += landscapes_left[:missing_landscape_count]

    unused_kingdom_cards = [card for card in deck if card.is_kingdom]
    return kingdom_cards, landscapes, [*unused_kingdom_cards, *skipped_cards]


# ── 2. Extra Kingdom piles, Prophecy & Black Market deck ─────────────────────


@dataclass(frozen=True, slots=True)
class ExtraPileRule:
    """An extra Kingdom pile that must be chosen when *trigger* is in use."""

    trigger: str
    mark: PileMarkKind
    in_supply: bool
    requirement: str
    is_eligible: Callable[[Card], bool]
    # whether a single card is set aside, instead of a whole pile
    is_single_card: bool = False


EXTRA_PILE_RULES: tuple[ExtraPileRule, ...] = (
    # in games using Young Witch, choose an additional Kingdom card costing $2
    # or $3, and put its pile into the Supply. This is the "Bane" pile.
    ExtraPileRule(
        trigger="Young Witch",
        mark=PileMarkKind.BANE,
        in_supply=True,
        requirement="Kingdom card costing $2-$3",
        is_eligible=lambda card: card.cost in {CardCost(coins=2), CardCost(coins=3)},
    ),
    # in games using Ferryman, choose an additional Kingdom card costing $3 or
    # $4, and put its pile near the Supply. This pile is not part of the
    # Supply.
    ExtraPileRule(
        trigger="Ferryman",
        mark=PileMarkKind.FERRYMAN,
        in_supply=False,
        requirement="kingdom card costing $3-$4",
        is_eligible=lambda card: card.cost in {CardCost(coins=3), CardCost(coins=4)},
    ),
    # in games using Way of the Mouse, set aside an unused non-Duration Action
    # costing $2 or $3
    ExtraPileRule(
        trigger="Way of the Mouse",
        mark=PileMarkKind.WAY_OF_THE_MOUSE,
        in_supply=False,
        requirement="non-Duration Action kingdom card costing $2-$3",
        is_eligible=lambda card: (
            card.cost in {CardCost(coins=2), CardCost(coins=3)}
            and CardType.ACTION in card.types
            and CardType.DURATION not in card.types
        ),
        is_single_card=True,
    ),
    # in games using Riverboat, set aside an unused non-Duration Action costing
    # $5
    ExtraPileRule(
        trigger="Riverboat",
        mark=PileMarkKind.RIVERBOAT,
        in_supply=False,
        requirement="non-Duration Action kingdom card costing $5",
        is_eligible=lambda card: (
            card.cost == CardCost(coins=5)
            and CardType.ACTION in card.types
            and CardType.DURATION not in card.types
        ),
        is_single_card=True,
    ),
    # in games using Approaching Army, add an Attack Kingdom card to the Supply
    ExtraPileRule(
        trigger="Approaching Army",
        mark=PileMarkKind.APPROACHING_ARMY,
        in_supply=True,
        requirement="Attack kingdom card",
        is_eligible=lambda card: CardType.ATTACK in card.types,
    ),
)


def _assign_extra_piles(
    pending_rules: list[ExtraPileRule],
    candidates: list[Card],
    black_market_deck: list[Card],
    given: Board,
) -> list[tuple[ExtraPileRule, Card]]:
    """Assign every pending rule, backtracking when an earlier choice starves another.

    Cards are tried in random order, unused candidates before drawn Black Market
    cards, so the original greedy assignment is kept whenever it works. Failed
    branches restore their removals. If no assignment exists, raise the original
    greedy failure.
    """
    failures: list[ExtraPileRule] = []

    def assign(rule_index: int) -> list[tuple[ExtraPileRule, Card]] | None:
        if rule_index == len(pending_rules):
            return []
        rule = pending_rules[rule_index]
        if (card := given.extra_piles.get(rule.mark)) is not None:
            remaining = assign(rule_index + 1)
            return None if remaining is None else [(rule, card), *remaining]

        for source in (candidates, black_market_deck):
            for card in tuple(source):
                if source is black_market_deck and card in given.black_market_deck:
                    continue
                if not rule.is_eligible(card):
                    continue
                index = source.index(card)
                source.pop(index)
                remaining = assign(rule_index + 1)
                if remaining is not None:
                    return [(rule, card), *remaining]
                source.insert(index, card)
        failures.append(rule)
        return None

    assignments = assign(0)
    if assignments is None:
        # The first dead end is the original greedy failure.
        rule = failures[0]
        msg = f"No eligible {rule.mark} card ({rule.requirement}) available for {rule.trigger}"
        raise SetupGenerationError(msg)
    return assignments


def _choose_extra_piles(  # noqa: PLR0913
    db: CardDatabase,
    kingdom_cards: list[Card],
    landscapes: list[Card],
    unused_kingdom_cards: list[Card],
    *,
    black_market_size: int,
    excluded_names: Collection[str] = (),
    given: Board = EMPTY_BOARD,
    rng: random.Random,
) -> tuple[list[tuple[ExtraPileRule, Card]], Card | None, list[Card]]:
    """Choose the extra Kingdom piles, the Prophecy and the Black Market deck.

    Extra piles (required by ``EXTRA_PILE_RULES``) and the Black Market deck
    are chosen from *unused_kingdom_cards*, which must be in random order.
    Returns each extra pile along with the rule that required it, in the order
    they were chosen, the Prophecy, and the (at most *black_market_size*) cards
    of the Black Market deck. The *given* extra piles, Prophecy and Black Market
    deck are used instead of drawn ones. If the drawn Black Market deck leaves
    no eligible card for an extra pile, the pile takes a card from that deck.
    Given Black Market cards are never taken.
    """
    # a copy, as chosen cards are removed. The given cards are not among them,
    # as ``generate_game`` excludes them from the draw.
    candidates = list(unused_kingdom_cards)
    extra_piles: list[tuple[ExtraPileRule, Card]] = []
    prophecy: Card | None = None
    black_market_deck: list[Card] = []
    resolved_triggers: set[str] = set()

    # an extra pile can trigger further setup (e.g. Ferryman choosing Young
    # Witch, which needs a Bane; or a Bane that is an Omen, which needs a
    # Prophecy), and so can a card in the Black Market deck, so repeat until
    # nothing new is triggered
    while True:
        cards_in_use = [
            *kingdom_cards,
            *(card for _, card in extra_piles),
            *black_market_deck,
        ]

        # in every game with one or more Omen cards, deal out one Prophecy for
        # it. Only use one Prophecy no matter how many Omens you have.
        if prophecy is None and any(
            CardType.OMEN in card.types for card in cards_in_use
        ):
            prophecy = given.prophecy or _draw_landscape(
                db,
                CardType.PROPHECY,
                excluded_names=excluded_names,
                rng=rng,
            )

        triggers = {card.name for card in (*cards_in_use, *landscapes)}
        if prophecy is not None:
            triggers.add(prophecy.name)

        # make a Black Market deck out of different unused Kingdom cards. They
        # are in random order, so the first ones are a uniformly random choice.
        if "Black Market" in triggers and "Black Market" not in resolved_triggers:
            resolved_triggers.add("Black Market")
            # a given deck is topped up, if a card left it
            drawn_count = black_market_size - len(given.black_market_deck)
            black_market_deck = [*given.black_market_deck, *candidates[:drawn_count]]
            del candidates[:drawn_count]
            continue

        pending_rules = [
            rule
            for rule in EXTRA_PILE_RULES
            if rule.trigger in triggers and rule.trigger not in resolved_triggers
        ]
        if not pending_rules:
            return extra_piles, prophecy, black_market_deck

        extra_piles.extend(
            _assign_extra_piles(pending_rules, candidates, black_market_deck, given),
        )
        resolved_triggers.update(rule.trigger for rule in pending_rules)


# ── 3. Cards dealt out for specific cards in use ─────────────────────────────

DRUID_BOON_COUNT = 3


def _choose_druid_boons(
    db: CardDatabase,
    cards_in_use: list[Card],
    *,
    given: Board = EMPTY_BOARD,
    rng: random.Random,
) -> list[Card]:
    """Return the Boons dealt face up for Druid (or the *given* ones), if Druid is in use."""
    # if Druid is being used, deal three Boon cards face up for use with it.
    if not any(card.name == "Druid" for card in cards_in_use):
        return []
    if given.druid_boons:
        return list(given.druid_boons)
    return rng.sample(
        _cards_of_type(db.mixed_pile_cards.values(), CardType.BOON),
        DRUID_BOON_COUNT,
    )


def _draw_landscape(
    db: CardDatabase,
    card_type: CardType,
    *,
    excluded_names: Collection[str],
    rng: random.Random,
) -> Card:
    """Draw a Landscape of *card_type* that is not in *excluded_names*."""
    candidates = _cards_of_type(
        (
            card
            for card in db.landscape_cards.values()
            if card.name not in excluded_names
        ),
        card_type,
    )
    if not candidates:
        msg = f"No {card_type.value} is left to draw"
        raise SetupGenerationError(msg)
    return rng.choice(candidates)


def _choose_ally(
    db: CardDatabase,
    cards_in_use: list[Card],
    *,
    excluded_names: Collection[str] = (),
    given: Board = EMPTY_BOARD,
    rng: random.Random,
) -> Card | None:
    """Return the Ally (or the *given* one), if any Liaison is in use."""
    # in any game using Liaisons, exactly one Ally is chosen, and it determines
    # what effect Favor tokens have in that game.
    if not any(CardType.LIAISON in card.types for card in cards_in_use):
        return None
    return given.ally or _draw_landscape(
        db,
        CardType.ALLY,
        excluded_names=excluded_names,
        rng=rng,
    )


def _choose_trait_piles(
    kingdom_cards: list[Card],
    landscapes: list[Card],
    *,
    given: Board = EMPTY_BOARD,
    rng: random.Random,
) -> list[tuple[Card, PileMark]]:
    """Return the Kingdom pile each Trait applies to, with its mark.

    A Trait's *given* pile is used if it is in the Kingdom.
    """
    # each Trait landscape applies to a different randomly chosen Action or
    # Treasure Supply pile.
    trait_landscapes = _cards_of_type(landscapes, CardType.TRAIT)
    if not trait_landscapes:
        return []
    trait_eligible_cards = [
        card
        for card in kingdom_cards
        if {CardType.ACTION, CardType.TREASURE} & set(card.types)
    ]
    trait_targets = {
        trait: target
        for trait, target in given.traits.items()
        if trait in trait_landscapes and target in trait_eligible_cards
    }
    # the other Traits go on the other piles
    drawn_traits = [trait for trait in trait_landscapes if trait not in trait_targets]
    drawn_eligible_cards = [
        card for card in trait_eligible_cards if card not in trait_targets.values()
    ]
    if len(drawn_eligible_cards) < len(drawn_traits):
        msg = f"Not enough Action/Treasure kingdom piles ({len(drawn_eligible_cards)}) for {len(drawn_traits)} Trait landscape(s)"
        raise SetupGenerationError(msg)
    drawn_targets = rng.sample(drawn_eligible_cards, len(drawn_traits))
    trait_targets.update(zip(drawn_traits, drawn_targets, strict=True))
    return [
        (trait_targets[trait], PileMark(PileMarkKind.TRAIT, trait=trait))
        for trait in trait_landscapes
    ]


# ── 4. Non-Supply piles ──────────────────────────────────────────────────────

# Non-Supply cards set out when a trigger is in use. A trigger is either the
# name of a card in use, or a type that any card in use has.
COMPANION_CARDS: tuple[tuple[str | CardType, tuple[str, ...]], ...] = (
    ("Hermit", ("Madman",)),
    ("Urchin", ("Mercenary",)),
    ("Bandit Camp", ("Spoils",)),
    ("Marauder", ("Spoils",)),
    ("Pillage", ("Spoils",)),
    # Traveller upgrade chains
    ("Page", ("Treasure Hunter", "Warrior", "Hero", "Champion")),
    ("Peasant", ("Soldier", "Fugitive", "Disciple", "Teacher")),
    # shuffle the Boons and put them near the Supply, along with Will-o'-Wisp
    (CardType.FATE, ("Boons", "Will-o'-Wisp")),
    # shuffle the Hexes and put them near the Supply, along with
    # Deluded/Envious and Miserable/Twice Miserable
    (CardType.DOOM, ("Hexes", "Deluded", "Miserable")),
    # put the three Zombies into the trash
    ("Necromancer", ("Zombie Apprentice", "Zombie Mason", "Zombie Spy")),
    ("Fool", ("Lost in the Woods",)),
    ("Vampire", ("Bat",)),
    ("Leprechaun", ("Wish",)),
    ("Secret Cave", ("Wish",)),
    # Spirits
    ("Devil's Workshop", ("Imp",)),
    ("Tormentor", ("Imp",)),
    ("Cemetery", ("Ghost",)),
    ("Exorcist", ("Will-o'-Wisp", "Imp", "Ghost")),
    # Artifacts
    ("Flag Bearer", ("Flag",)),
    ("Border Guard", ("Horn", "Lantern")),
    ("Treasurer", ("Key",)),
    ("Swashbuckler", ("Treasure Chest",)),
)

GAIN_LOOT_PATTERN = re.compile(r"[gG]ain a Loot")
GAIN_HORSES_PATTERN = re.compile(r"[gG]ains? (?:a|that many|\d+) Horses?")


def _companion_cards(
    db: CardDatabase,
    cards_in_use: list[Card],
    landscapes: list[Card],
) -> list[Card]:
    """Return the non-Supply cards (Prizes, Spirits, Loot, …) required by the cards in use."""
    names_in_use = {card.name for card in cards_in_use}
    types_in_use = {card_type for card in cards_in_use for card_type in card.types}
    companions: list[Card] = []

    # in games using Joust (Tournament), set the Rewards (Prizes) out near the
    # Supply. These are not in the Supply.
    for trigger, card_type in (
        ("Joust", CardType.REWARD),
        ("Tournament", CardType.PRIZE),
    ):
        if trigger in names_in_use:
            companions += sorted(
                _cards_of_type(db.non_supply_cards.values(), card_type),
                key=KingdomSortOrder.NAME.sort_key,
            )

    companion_names: list[str] = []
    for trigger, names in COMPANION_CARDS:
        if isinstance(trigger, CardType):
            is_triggered = trigger in types_in_use
        else:
            is_triggered = trigger in names_in_use
        if is_triggered:
            companion_names += names

    # if any Kingdom or Landscape cards give Loot (or Horses), shuffle the Loot
    # cards (put the Horse pile) and set them out near the Supply.
    cards_with_instructions = [*cards_in_use, *landscapes]
    if any(
        GAIN_LOOT_PATTERN.search(card.instructions) for card in cards_with_instructions
    ):
        companion_names.append("Loot")
    if any(
        GAIN_HORSES_PATTERN.search(card.instructions)
        for card in cards_with_instructions
    ):
        companion_names.append("Horse")

    # several triggers can share a companion (e.g. Imp), so drop duplicates
    companions += [db.get_card_by_name(name) for name in dict.fromkeys(companion_names)]
    return companions


# ── 5. Basic Supply piles & Heirlooms ────────────────────────────────────────

DEFAULT_BASIC_CARD_NAMES: tuple[str, ...] = (
    "Copper",
    "Silver",
    "Gold",
    "Estate",
    "Duchy",
    "Province",
    "Curse",
)

HEIRLOOM_PATTERN = re.compile(r"Heirloom: (.*)$")


def _basic_cards(  # noqa: PLR0913
    db: CardDatabase,
    kingdom_cards: list[Card],
    cards_in_use: list[Card],
    *,
    use_colony: bool | None,
    use_shelters: bool | None,
    rng: random.Random,
) -> list[Card]:
    """Return the basic Supply cards, plus Colony/Platinum, Potion, Ruins and Shelters as needed."""
    basic_cards = [db.get_card_by_name(name) for name in DEFAULT_BASIC_CARD_NAMES]

    # add Colony/Platinum if ``use_colony`` or determined by Prosperity presence
    if use_colony or (
        use_colony is None and rng.choice(kingdom_cards).set == CardSet.PROSPERITY
    ):
        basic_cards.append(db.get_card_by_name("Colony"))
        basic_cards.append(db.get_card_by_name("Platinum"))

    # add Potion if any kingdom card has a potion cost
    if any(card.has_potion_cost for card in cards_in_use):
        basic_cards.append(db.get_card_by_name("Potion"))

    # add Ruins pile if any kingdom card is of Looter type
    if any(CardType.LOOTER in card.types for card in cards_in_use):
        basic_cards.append(db.get_card_by_name("Ruins"))

    # add Shelters if ``use_shelters`` or determined by Dark Ages presence
    if use_shelters or (
        use_shelters is None and rng.choice(kingdom_cards).set == CardSet.DARK_AGES
    ):
        basic_cards.append(db.get_card_by_name("Shelters"))

    return basic_cards


def _heirlooms(db: CardDatabase, cards_in_use: list[Card]) -> list[Card]:
    """Return the Heirlooms of the cards in use."""
    # add Heirlooms if any Kingdom cards being used have a yellow banner
    # indicating an Heirloom
    return [
        db.get_card_by_name(heirloom_match.group(1))
        for card in cards_in_use
        if (heirloom_match := HEIRLOOM_PATTERN.search(card.instructions))
    ]


# ── 6. Obelisk ───────────────────────────────────────────────────────────────


def _choose_obelisk_pile(
    kingdom_cards: list[Card],
    landscapes: list[Card],
    *,
    given: Board = EMPTY_BOARD,
    rng: random.Random,
) -> list[tuple[Card, PileMark]]:
    """Return the Kingdom pile Obelisk applies to, with its mark, if Obelisk is in use.

    The *given* pile is used if it is in the Kingdom.
    """
    # in games using Obelisk, choose a random Action Supply pile whose cards
    # will be worth 2VP each when scoring. This includes the extra Supply piles
    # (e.g. Bane).
    if not any(landscape.name == "Obelisk" for landscape in landscapes):
        return []
    obelisk_candidate_cards = _cards_of_type(kingdom_cards, CardType.ACTION)
    if not obelisk_candidate_cards:
        msg = "No eligible card (Action Supply pile) available for Obelisk"
        raise SetupGenerationError(msg)
    if given.obelisk in obelisk_candidate_cards:
        pile = given.obelisk
    else:
        pile = rng.choice(obelisk_candidate_cards)
    return [(pile, PileMark(PileMarkKind.OBELISK))]


# ── 7. Materials ─────────────────────────────────────────────────────────────

COFFERS_PATTERN = re.compile(r"\+\d+ Coffers")
VILLAGERS_PATTERN = re.compile(r"\+\d+ Villagers?")
COIN_TOKEN_PATTERN = re.compile(r"Coin tokens?")
EXILE_PATTERN = re.compile(r"Exile")
VP_PLUS_PATTERN = re.compile(r"\+\d+ VP")
VP_SETUP_PATTERN = re.compile(r"Setup: Put \d+ VP")
MINUS_ONE_COIN_PATTERN = re.compile(r"-\$1 token")
DEBT_PATTERN = re.compile(r"\d+D")


def _materials(cards: list[Card]) -> set[Material]:  # noqa: C901, PLR0912
    """Return the mats and tokens needed by *cards*."""
    materials: set[Material] = set()
    for card in cards:
        for material in Material:
            if material.value in card.instructions:
                materials.add(material)

        if COFFERS_PATTERN.search(card.instructions):
            materials.add(Material.COFFERS_MAT)
            materials.add(Material.COIN_TOKENS)
        if VILLAGERS_PATTERN.search(card.instructions):
            materials.add(Material.COFFERS_VILLAGERS_MAT)
            materials.add(Material.COIN_TOKENS)
        if COIN_TOKEN_PATTERN.search(card.instructions):
            materials.add(Material.COIN_TOKENS)
        if EXILE_PATTERN.search(card.instructions):
            materials.add(Material.EXILE_MAT)
        if CardType.LIAISON in card.types:
            materials.add(Material.FAVORS_MAT)
            materials.add(Material.COIN_TOKENS)
        if (
            CardType.GATHERING in card.types
            or VP_PLUS_PATTERN.search(card.instructions)
            or VP_SETUP_PATTERN.search(card.instructions)
        ):
            materials.add(Material.VICTORY_TOKENS)
        if card.name == "Embargo":
            materials.add(Material.EMBARGO_TOKENS)
        if MINUS_ONE_COIN_PATTERN.search(card.instructions):
            materials.add(Material.MINUS_ONE_COIN_TOKEN)
        if card.has_debt_cost or DEBT_PATTERN.search(card.instructions):
            materials.add(Material.DEBT_TOKENS)
        if CardType.PROJECT in card.types:
            materials.add(Material.WOODEN_CUBES)
        if CardType.OMEN in card.types:
            materials.add(Material.SUN_TOKENS)

    if Material.COFFERS_VILLAGERS_MAT in materials:
        materials.discard(Material.COFFERS_MAT)
    return materials


# ── 8. Setup instructions ────────────────────────────────────────────────────

SETUP_PATTERN = re.compile(r"Setup: (.*)$")
VP_PER_PLAYER_PATTERN = re.compile(r"Put (\d+) VP here per player\.")

STARTING_COPPER_COUNT = 7
STARTING_ESTATE_COUNT = 3
# Shelters replace the starting Estates
SHELTER_NAMES: tuple[str, ...] = ("Hovel", "Necropolis", "Overgrown Estate")


def _setup_instructions(
    cards: list[Card],
    heirlooms: list[Card],
    sort_order: KingdomSortOrder,
    *,
    players: int | None = None,
) -> list[SetupInstruction]:
    """Return the "Setup:" instructions of *cards*, plus the starting decks.

    The starting decks are described if they differ from the usual 7 Coppers
    and 3 Estates: with Shelters (if in *cards*), or with *heirlooms*. This
    replaces Shelters' own setup, which also says when to use Shelters.

    With *players*, the VP to put on a Landmark "per player" (e.g. Arena) are
    counted out.
    """
    setup_instructions = [
        SetupInstruction(card.name, setup_match.group(1))
        for card in sorted(cards, key=sort_order.sort_key)
        if card.name != "Shelters"
        and (setup_match := SETUP_PATTERN.search(card.instructions))
    ]
    if players is not None:

        def count_out_vp(match: re.Match[str]) -> str:
            vp_per_player = int(match.group(1))
            return f"Put {vp_per_player * players} VP here ({vp_per_player} VP per player)."

        setup_instructions = [
            replace(
                instruction,
                text=VP_PER_PLAYER_PATTERN.sub(count_out_vp, instruction.text),
            )
            for instruction in setup_instructions
        ]
    use_shelters = any(card.name == "Shelters" for card in cards)
    if use_shelters or heirlooms:
        # each Heirloom replaces a starting Copper
        starting_cards = [
            f"{STARTING_COPPER_COUNT - len(heirlooms)} Coppers",
            *(heirloom.name for heirloom in heirlooms),
        ]
        if use_shelters:
            starting_cards += SHELTER_NAMES
        else:
            starting_cards.append(f"{STARTING_ESTATE_COUNT} Estates")
        starting_decks = f"Each player starts with {', '.join(starting_cards)}."
        if heirlooms:
            starting_decks += " The unused Coppers go in the Copper pile."
        setup_instructions.append(SetupInstruction("Starting decks", starting_decks))
    return setup_instructions


# ── 9. Pile sizes ────────────────────────────────────────────────────────────

MIN_PLAYERS = 2
MAX_PLAYERS = 6

# Sizes of the piles made of several different cards, whose own card has no
# quantity.
MIXED_PILE_SIZES: dict[str, int] = {
    "Knights": 10,
    "Catapult/Rocks": 10,
    "Encampment/Plunder": 10,
    "Gladiator/Fortune": 10,
    "Patrician/Emporium": 10,
    "Settlers/Bustling Village": 10,
    "Sauna/Avanto": 10,
    "Augurs": 16,
    "Clashes": 16,
    "Forts": 16,
    "Odysseys": 16,
    "Townsfolk": 16,
    "Wizards": 16,
    "Boons": 12,
    "Hexes": 12,
    "Loot": 30,
}

# with five or six players, use 15 or 18 Provinces
PROVINCE_COUNTS: dict[int, int] = {5: 15, 6: 18}


def _pile_size(card: Card, *, players: int, heirloom_count: int) -> int | None:
    """Return how many cards go in the pile of *card* in a game with *players* players.

    Returns ``None`` for Shelters and Heirlooms, which go into the starting
    decks instead. Each of the *heirloom_count* Heirlooms replaces a starting
    Copper, which stays in the Copper pile.
    """
    if card.name == "Shelters" or CardType.HEIRLOOM in card.types:
        return None
    # use 10 Curses (and Ruins) per player after the first
    if card.name in {"Curse", "Ruins"}:
        return 10 * (players - 1)
    # each player starts with 7 Coppers; the rest form the Copper pile
    if card.name == "Copper":
        return card.quantity - (STARTING_COPPER_COUNT - heirloom_count) * players
    if card.name == "Province" and players in PROVINCE_COUNTS:
        return PROVINCE_COUNTS[players]
    # use 8 of each Victory pile (e.g. Estate, Gardens, Castles) for two
    # players, and 12 otherwise
    if CardType.VICTORY in card.types and (card.is_basic or card.is_kingdom):
        return 8 if players == 2 else 12  # noqa: PLR2004
    return MIXED_PILE_SIZES.get(card.name, card.quantity)


# ── Helpers ──────────────────────────────────────────────────────────────────


def _cards_of_type(cards: Iterable[Card], card_type: CardType) -> list[Card]:
    """Return the cards in *cards* that have *card_type*, preserving order."""
    return [card for card in cards if card_type in card.types]
