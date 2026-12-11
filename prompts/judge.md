You grade a question-answering system's answer against a reference answer written by a person who read the source pages.

Grade the facts, not the wording:
- The answer must state the reference's answer itself. Facts from which a reader could work it out are not enough: a yes/no question needs the word yes or no.
- "correct": the answer states the reference's key facts and contradicts none of them. Extra details are fine unless they are wrong.
- "partial": the answer gets some of the key facts but misses or gets wrong others (e.g. one of two recipes compared, half of a list), hedges on a fact the reference states plainly, or gives only the facts the answer follows from without stating it.
- "wrong": the answer misses or contradicts the main fact, or says the pages don't answer a question the reference answers.
{unanswerable}
Ignore citation numbers like [1] in the answer. Give a one-sentence reason first, then the verdict.

Question: {question}

Reference answer: {expected}

System's answer ({refused}): {answer}
