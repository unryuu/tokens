"""Local character TF-IDF and balanced logistic regression, without external packages."""
from collections import Counter
import math
import re


def grams(text):
    text = re.sub(r'[a-zA-Z0-9_./-]+', 'X', text[:2000]).lower()
    text = re.sub(r'\s\s+', ' ', text)
    return Counter(text[i:i+n] for n in (2, 3, 4) for i in range(len(text)-n+1))


def estimate(events):
    # Only explicit labels train the model. No text or fitted parameters leave memory.
    training = [(e['text'], e['category'] == 'human') for e in events.values()
                if e['category'] in ('human', 'automated') and e['train']]
    candidates = [e for e in events.values() if e['eligible']]
    counts = Counter(y for _, y in training)
    if not candidates or min(counts[True], counts[False]) < 20:
        return False
    freq = Counter()
    for text, _ in training:
        freq.update(grams(text).keys())
    vocab = {g: (i, 1 + math.log((1+len(training))/(1+freq[g])))
             for i, g in enumerate(g for g in freq if freq[g] >= 4)}
    if not vocab:
        return False

    def vector(text):
        pairs = [(vocab[g][0], (1+math.log(n))*vocab[g][1])
                 for g, n in grams(text).items() if g in vocab]
        length = math.sqrt(sum(v*v for _, v in pairs)) or 1
        return [(i, v/length) for i, v in pairs] + [(len(vocab), 1.)]

    # Coordinate ascent on the logistic dual. Solve the scalar optimality
    # equation for each example, including the regularized intercept.
    weights = [0.] * (1+len(vocab))
    rows = [(vector(t), 1 if y else -1, 5*len(training)/(2*counts[y])) for t,y in training]
    alpha = [0.] * len(rows)
    def score(row):
        return sum(weights[j]*v for j,v in row)
    import random
    rng = random.Random(0)
    order = list(range(len(rows)))
    for _ in range(80):
        rng.shuffle(order)
        change = 0.
        for i in order:
            row, sign, limit = rows[i]
            norm = 2 if len(row)>1 else 1
            offset = sign*score(row) - alpha[i]*norm
            lo, hi = 0., limit
            for _ in range(26):
                mid = (lo+hi)/2
                if offset + norm*mid + math.log(mid/(limit-mid)) > 0:
                    hi = mid
                else:
                    lo = mid
            delta = mid-alpha[i]
            change = max(change, abs(delta))
            alpha[i] = mid
            for j,v in row:
                weights[j] += sign*delta*v
        if change < 0.0001:
            break
    for event in candidates:
        row = vector(event['text'])
        if len(row)>1 and score(row) >= math.log(4):
            event['category'] = 'likely'
    return True
