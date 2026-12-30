"""Makes a run shorter, or longer if it doesn't arrive yet: `route.py improve`, and a search with `time`. docs/route.md has more."""
import bisect, concurrent.futures, os, random, re, subprocess

BATCH = 12   # searches at a time: always as many, so that what comes out doesn't depend on the number of threads
SPAN = 32


class Lead:
    """Inputs that lead to a state which is ahead of the run by so many layers."""
    def __init__(self, way, by, score): self.way, self.by, self.score, self.tries = way, by, score, 0


class Mender:
    def __init__(self, order, folder, run, memory, threads, say=print):
        """order: a call of beam.c, whose fourth word is the file for what it finds. run: the inputs after the start, one for each
        layer. memory: addresses of bytes on which the score hangs."""
        self.order, self.memory, self.threads, self.say = order, memory, threads, say
        self.folder = folder
        os.makedirs(folder, exist_ok=True)
        self.random = random.Random(1)
        self.frames, self.leads, self.jobs = 0, [], 0
        self.take(run)

    def call(self, name, way, *more):
        """What beam.c says, and the ways that it leaves: to the goal, and to states that are ahead."""
        known, other, *outs = files = [os.path.join(self.folder, name + end) for end in ('.run', '.way', '.out', '.out.most', '.out.last')]
        for path, w in (known, self.run), (other, way):
            with open(path, 'w') as f: f.write(''.join('%x %x\n' % p for p in w or []))
        cmd = self.order[:3] + outs[:1] + self.order[4:] + ['--run', known, '--every', '0', '--seen', '16', '--threads', '1'] + ['--way', other] * (way is not None) + list(more)
        r = subprocess.run(cmd, capture_output=True, text=True)
        if os.environ.get('MEND'): print(' '.join(more), r.stderr, end='')
        found = []
        for path in outs:
            if not os.path.exists(path): found.append(None); continue
            with open(path) as f: found.append([tuple(int(x, 16) for x in line.split()) for line in f])
        for path in files:
            if os.path.exists(path): os.remove(path)
        if r.returncode not in (0, 1): raise RuntimeError('a window failed: %s' % (r.stderr or r.stdout)[-300:])
        self.frames += sum(int(n) for n in re.findall(r'layers, (\d+) frames', r.stdout))
        return r.stdout, found

    def take(self, run):
        """This is the run from now on."""
        self.run = run
        text = self.call('play', None, '--window', '0')[0]
        n, score, says = re.search(r"run: (\d+) inputs, score (-?\d+), (\w+)", text).groups()
        self.arrives, self.score, self.run = says == 'arrives', (int(n), -int(score)), run[:int(n)]
        self.top = [int(x) for x in re.search(r'top:(.*)', text).group(1).split()]
        # where it is slower than at its best
        n = len(self.run)
        pace = [self.top[min(i + SPAN, n)] - self.top[i] for i in range(max(n - SPAN, 1))]
        best = max(sorted(pace)[len(pace) * 9 // 10], 1)
        self.lost = [max(0.0, 1 - p / best) for p in pace]
        for l in self.leads: l.by = self.ahead(l.score, len(l.way))
        self.leads = [l for l in self.leads if l.by > 0]

    def ahead(self, score, at): return bisect.bisect_right(self.top, score) - 1 - at

    def window(self, job):
        """One search: (score, run) if it arrives, and the leads that it has found."""
        n, lead, at, size, width, windows, lens, quota = job
        way = lead.way if lead else self.run
        text, (arrived, *ahead) = self.call('w%d' % n, lead and way, '--from', str(at), '--window', str(size), '--windows', str(windows), *(['--lens', lens] if lens else []), '--quota', str(quota), '--width', str(width))
        if arrived:
            m = re.search(r'mended: (\d+) inputs, score (-?\d+)', text)
            return ((int(m.group(1)), -int(m.group(2))) if m else (at + len(arrived), 0), way[:at] + arrived), []
        said = re.findall(r'ahead: by (\d+) after \d+ inputs, score (-?\d+)', text)
        return None, [Lead(way[:at] + w, int(by), int(score)) for w, (by, score) in zip([w for w in ahead if w], said)]

    def plan(self, n, lead, width):
        """What one search does. Half of it is chance: windows of different lengths, and niches by a few of the bytes, some without
        their lowest bits, so that each keeps states of another kind."""
        r = self.random
        memory = r.sample(self.memory, min(len(self.memory), r.randint(2, 5)))
        lens = ','.join('%x:%d' % (a, r.randrange(6)) for a in memory)
        if lead:
            lead.tries += 1
            back = r.choice((8, 16, 32, 64, 96))
            at, size = max(0, len(lead.way) - back), back + r.choice((32, 64))
        else: at, size = r.choices(range(len(self.weight)), self.weight)[0], r.choice((64, 96, 128))
        return n, lead, at, size, width, 1, lens, r.choice((1, 3))

    def round(self, width):
        """A batch of searches: some from places before the run loses time, the others from states that are ahead already. Did the
        run get better?"""
        self.weight = [sum(self.lost[i + 8:i + 96]) for i in range(len(self.lost))]
        some = sorted(self.leads, key=lambda l: -l.by * 0.8 ** l.tries)[:4]
        jobs = []
        for i in range(BATCH):
            self.jobs += 1
            jobs.append(self.plan(self.jobs, some[i % len(some)] if some and i % 4 else None, width))
        with concurrent.futures.ThreadPoolExecutor(self.threads) as pool: found = list(pool.map(self.window, jobs))
        best = min((arrived for arrived, _ in found if arrived and arrived[0] < self.score), key=lambda a: a[0], default=None)
        for l in (l for _, leads in found for l in leads):
            if not any(l.way == k.way or (len(l.way), l.score) == (len(k.way), k.score) for k in self.leads): self.leads.append(l)
        if best: self.take(best[1])
        self.say('  %d inputs, score %d; %d searches, %.2f million frames; ahead: %s' % (len(self.run), -self.score[1], self.jobs, self.frames / 1e6,
                 ', '.join('%d after %d' % (l.by, len(l.way)) for l in sorted(self.leads, key=lambda l: -l.by)[:3]) or 'nobody'), flush=True)
        return best is not None
