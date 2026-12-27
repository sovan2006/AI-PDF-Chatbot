import logging
from functools import reduce

from sqlalchemy import func, literal_column, select

logger = logging.getLogger("documind")

MAX_LEXICAL_TERMS = 64

STOPWORDS = frozenset(
    """
    a an the is are was were be been being
    how what which when where why who whom
    do does did can could will would should
    of in on at to for from by with and or
    as it its this that these those i you we
    they he she whether

    কীভাবে কিভাবে কী কি কেন কখন কোথায়
    কে কোন করা করে হয় হয়ে হয়ে যায়
    এবং ও এর এই ঐ একটি জন্য থেকে দিয়ে

    कैसे क्या क्यों कौन कब कहाँ किस
    है हैं था थे थी का की के को
    से में पर और या एक इस उस लिए
    कर करें करता करती करते जाता जाती जाते
    ने
    """.split()
)


def filtered_or_query(session, normalized):
    configuration = literal_column("'simple'::regconfig")

    vector = func.to_tsvector(
        configuration,
        normalized,
    )

    statement = select(func.tsvector_to_array(vector))

    lexemes = session.execute(statement).scalar_one()

    terms = tuple(dict.fromkeys(term for term in lexemes if term not in STOPWORDS))

    if not terms:
        return None

    if len(terms) > MAX_LEXICAL_TERMS:
        logger.warning(
            "sparse_lexical_terms_truncated original_count=%d limit=%d",
            len(terms),
            MAX_LEXICAL_TERMS,
        )
        terms = terms[:MAX_LEXICAL_TERMS]

    queries = [func.plainto_tsquery(configuration, term) for term in terms]

    return reduce(
        lambda left, right: left.op("||")(right),
        queries,
    )
