"""Makes a run shorter, or longer if it doesn't reach the goal yet, by many short searches that begin within it: `route.py improve`,
and a search with `time` or a `budget`. docs/route.md says how well, and from whom the idea is.

One of these searches (mend.h) begins at a state of the run, or at a state that is ahead of it, with a narrow beam. It is worth
something if one of its states gets ahead of the run and the rest of the run, played from there, arrives sooner. What it found
otherwise, a state that is ahead but from which the rest doesn't fit, is a lead: others begin there.

Which place and which kind of beam will do is not known. So the place is chosen by what there is to save behind it, and the kind by
chance. The same seed gives the same searches, whatever the number of threads."""
import bisect, concurrent.futures, os, random, re, subprocess

BATCH = 12 # searches at a time: always as many, so that what comes out doesn't depend on the number of threads
SPAN = 32 # layers: over so many the pace of the run is taken, and of so many one state is kept to begin from
FAR, AGAIN = 0.7, 0.9 # a place is worth less for each SPAN before the next loss, and for each search that was there
HOLDS = 1, 2, 4, 8, 16, 32 # for so many layers the states of a search keep an input
WIDTHS = 1, 2, 4, 8, 16 # times the least width; each gets as many frames as the others


class Lead:
    """Inputs that lead to a state which is ahead of the run by so many layers."""
    def __init__(self, way, by, score): self.way, self.by, self.score = way, by, score


class Mender:
    def __init__(self, order, folder, run, memory, threads, agrees=lambda run, top, arrives: True, seed=1, hold=1, say=print):
        """order: a call of beam.c, whose fourth word is the file for what it finds. run: the inputs after the start, one for each
        layer. memory: addresses of bytes on which the score hangs. agrees(run, top, arrives): does the whole machine arrive as well, or
        else have the same highest scores? Another seed gives other searches. hold: for so many frames the question keeps an input."""
        self.order, self.memory, self.threads, self.agrees, self.hold, self.say = order, memory, threads, agrees, hold, say
        self.folder = folder
        os.makedirs(folder, exist_ok=True)
        self.random = random.Random(seed)
        self.frames, self.leads, self.jobs, self.refused, self.tries = 0, [], 0, 0, {}
        self.marks, self.marked = os.path.join(folder, 'marks'), None # what the searches read of the run, and for which program and run it is
        self.take(run)

    def call(self, name, way, *more, run=None):
        """What beam.c says, the ways that it leaves, to the goal and to states that are ahead, and how many frames it played."""
        known, other, *outs = files = [os.path.join(self.folder, name + end) for end in ('.run', '.way', '.out', '.out.most', '.out.last')]
        for path, w in (known, self.run if run is None else run), (other, way):
            with open(path, 'w') as f: f.write(''.join('%x %x\n' % p for p in w or []))
        cmd = self.order[:3] + outs[:1] + self.order[4:] + ['--run', known, '--every', '0', '--seen', '16', '--threads', '1'] + ['--way', other] * (way is not None) + list(more)
        r = subprocess.run(cmd, capture_output=True, text=True)
        found = []
        for path in outs:
            if not os.path.exists(path): found.append(None); continue
            with open(path) as f: found.append([tuple(int(x, 16) for x in line.split()) for line in f])
        for path in files:
            if os.path.exists(path): os.remove(path)
        if r.returncode not in (0, 1): raise RuntimeError('a window failed: %s' % (r.stderr or r.stdout)[-300:])
        return r.stdout, found, sum(int(n) for n in re.findall(r'layers, (\d+) frames', r.stdout))

    def worth(self, run):
        """The smaller the better: does it arrive, when, and with which score? If it doesn't, the score comes first. Then
        the inputs up to there, and the highest score after each of them."""
        text, _, played = self.call('play', None, '--window', '0', run=run)
        self.frames += played
        n, score, says = re.search(r"run: (\d+) inputs, score (-?\d+), (\w+)", text).groups()
        top, n, score = [int(x) for x in re.search(r'top:(.*)', text).group(1).split()], int(n), int(score)
        if says != 'arrives': n = top.index(score)
        return (0, n, -score) if says == 'arrives' else (1, -score, n), run[:n], top[:n + 1]

    def mark(self):
        """Plays the run once for all searches that begin within it (mend.h)."""
        if self.marked == (self.order[:2], self.run): return
        self.frames += self.call('play', None, '--window', '0', '--marks', self.marks)[2]
        self.marked = self.order[:2], self.run

    def take(self, run):
        """This is the run from now on."""
        self.value, self.run, self.top = self.worth(run)
        self.arrives, n = not self.value[0], len(self.run)
        # where it is slower than at its best
        pace = [self.top[min(i + SPAN, n)] - self.top[i] for i in range(max(n - SPAN, 1))]
        best = max(sorted(pace)[len(pace) * 9 // 10], 1)
        self.lost = [max(0.0, 1 - p / best) for p in pace] + [0.0] * (n + 1 - len(pace))
        self.after = [0.0] * (n + 2) # so much is lost from here on
        for i in range(n, -1, -1): self.after[i] = self.after[i + 1] + self.lost[i]
        self.next = [n] * (n + 2) # from here the next layer is lost by there; a run that doesn't arrive loses all at its end
        k = n
        for i in range(n, -1, -1):
            while k > i and self.after[i] - self.after[k] >= 1: k -= 1
            self.next[i] = k if self.after[i] >= 1 else i if self.arrives else n
        for l in self.leads: l.by = self.ahead(l.score, len(l.way))
        self.leads = [l for l in self.leads if l.by > 0]

    def ahead(self, score, at): return bisect.bisect_right(self.top, score) - 1 - at

    def window(self, job):
        """One search: (value, run) if it finds a better one, the leads that it has found, and its frames. It runs beside others, so it changes nothing here."""
        n, lead, at, size, width, lens, quota, hold = job
        way = lead.way if lead else self.run
        text, (arrived, *ahead), played = self.call('w%d' % n, lead and way, '--marks', self.marks, '--from', str(at), '--window', str(size), *(['--lens', lens] if lens else []), '--quota', str(quota), '--hold', str(hold), '--width', str(width))
        if arrived:
            m = re.search(r'mended: (\d+) inputs, score (-?\d+)', text)
            if not m: arrived = arrived[::self.hold] # a goal within the window: beam.c writes it frame by frame
            return ((0, int(m.group(1)), -int(m.group(2))) if m else (0, at + len(arrived), 0), way[:at] + arrived), [], played
        said = re.findall(r'ahead: by (\d+) after \d+ inputs, score (-?\d+)', text)
        leads = [Lead(way[:at] + w, int(by), int(score)) for w, (by, score) in zip([w for w in ahead if w], said)]
        if not self.arrives and leads and leads[0].score > self.top[-1]: return ((1, -leads[0].score, len(leads[0].way)), leads[0].way), leads, played
        return None, leads, played

    def idle(self):
        """Is there nothing to do? A run that is nowhere slower than at its best has no place to begin at."""
        return self.arrives and not self.leads and self.after[0] < 1

    def promise(self, at, by, cell):
        """How much is a search worth that goes on from a state at layer `at` which is ahead by `by`? What would be saved if nothing
        were lost from here on, less for a place far before the next loss, and less with every search that was there."""
        i = min(at + by, len(self.run))
        saved = by + self.after[i] if self.arrives else by + 2 * SPAN
        return saved * FAR ** ((self.next[i] - i) / SPAN) * AGAIN ** self.tries.get(cell, 0)

    def plan(self, by, lead, at, width):
        """What one search does. Much of it is chance: how far before the place it begins, how wide it is, for how long its states
        keep an input, and whether they have niches: by a few of the bytes, some without their lowest bits, so that each search
        keeps states of another kind."""
        r = self.random
        self.jobs += 1
        lens = ','.join('%x:%d' % (a, r.randrange(6)) for a in r.sample(self.memory, min(len(self.memory), r.randint(2, 5))))
        back = min(int(2 ** r.uniform(3, 7)), at)
        i = min(at + by, len(self.run)) # a loss that the run has can only show behind it
        size = back + r.choice((32, 64)) + (self.next[i] - i + SPAN if self.next[i] > i else 0)
        return self.jobs, lead, at - back, size, width * r.choices(WIDTHS, [1 / w for w in WIDTHS])[0], lens, r.choice((0, 0, 1, 3)), r.choices(HOLDS, [h / (h + 8) for h in HOLDS])[0]

    def round(self, width):
        """A batch of searches, from states of the run and from others that are ahead of it. Did the run get better?"""
        cells = {} # for each time the best state that is known
        for at in [*range(0, len(self.run) + 1, SPAN)] + [len(self.run)] * (not self.arrives): cells[at // SPAN] = 0, None, at
        for l in self.leads:
            c = len(l.way) // SPAN
            if c not in cells or l.by > cells[c][0]: cells[c] = l.by, l, len(l.way)
        jobs = []
        for i in range(BATCH):
            c = max(cells, key=lambda c: (self.promise(cells[c][2], cells[c][0], c), c))
            self.tries[c] = self.tries.get(c, 0) + 1
            jobs.append(self.plan(*cells[c], width))
        self.mark()
        with concurrent.futures.ThreadPoolExecutor(self.threads) as pool: found = list(pool.map(self.window, jobs))
        self.frames += sum(played for _, _, played in found)
        best, wrong = None, []
        for value, run in sorted((b for b, _, _ in found if b and b[0] < self.value), key=lambda b: b[0]):
            value, run, top = self.worth(run)
            if value < self.value and self.agrees(run, top, not value[0]): best = run; break
            wrong.append(run)
        self.refused += len(wrong)
        best_of = {} # of those in one cell only the best is ever used
        for l in self.leads + [l for _, leads, _ in found for l in leads if l.way not in wrong]:
            k = best_of.setdefault(len(l.way) // SPAN, l)
            if l.by > k.by: best_of[len(l.way) // SPAN] = l
        self.leads = list(best_of.values())
        if best is not None:
            self.take(best)
            self.say('  %d inputs%s, score %d, after %.1f million frames in %d searches' % (len(self.run), '' if self.arrives else ', no goal yet', self.top[-1], self.frames / 1e6, self.jobs), flush=True)
        return best is not None
