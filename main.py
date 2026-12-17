import sys
from os import environ, listdir

# Bit v-1 of a domain mask is set when value v is still possible.
# KEEP_GT[v] keeps values > v, KEEP_LT[v] keeps values < v.
KEEP_GT = tuple(~((1 << v) - 1) for v in range(10))
KEEP_LT = tuple((1 << max(v - 1, 0)) - 1 for v in range(10))
RANGE_MASK = tuple(
    tuple(((1 << (hi - lo + 1)) - 1) << (lo - 1) if lo >= 1 and hi >= lo else 0
          for hi in range(10))
    for lo in range(10))
POP = [i.bit_count() for i in range(256)]
MINV = [(i & -i).bit_length() if i else 0 for i in range(256)]
MAXV = [i.bit_length() for i in range(256)]

_struct_cache = {}
_dirty_caches = [dict() for _ in range(9)]


def struct_for(n):
    """Peers, lines, dirty-line bits and row/col of each cell, per size."""
    s = _struct_cache.get(n)
    if s is None:
        lines = ([tuple(range(r * n, (r + 1) * n)) for r in range(n)] +
                 [tuple(range(c, n * n, n)) for c in range(n)])
        peers = []
        for r in range(n):
            row = lines[r]
            for c in range(n):
                col = lines[n + c]
                peers.append(row[:c] + row[c + 1:] + col[:r] + col[r + 1:])
        line_bits = [(1 << r) | (1 << (n + c))
                     for r in range(n) for c in range(n)]
        row_of = [r for r in range(n) for _ in range(n)]
        col_of = list(range(n)) * n
        s = (peers, lines, line_bits, row_of, col_of)
        _struct_cache[n] = s
    return s


def solve_puzzle(nums, pos):
    """Solve one puzzle from the flat int list; return (domains, n, next)."""
    n = nums[pos]
    k = nums[pos + 1]
    pos += 2
    nn = n * n
    greater = [[] for _ in range(nn)]
    smaller = [[] for _ in range(nn)]
    indeg = [0] * nn
    neg_deg = [0] * nn
    p = pos + nn
    for _ in range(k):
        a = nums[p] * n + nums[p + 1]
        b = nums[p + 2] * n + nums[p + 3]
        p += 4
        greater[a].append(b)
        smaller[b].append(a)
        indeg[b] += 1
        neg_deg[a] -= 1
        neg_deg[b] -= 1

    # Longest-path bounds on the inequality DAG: lo[i] is 1 plus the longest
    # chain of smaller cells below i, hi[i] is n minus the longest chain
    # above i.  Seeding domains with [lo, hi] carries every chain's bound
    # through empty cells before search starts.
    lo = [1] * nn
    order = []
    stack = [i for i in range(nn) if indeg[i] == 0]
    spop = stack.pop
    sapp = stack.append
    oapp = order.append
    while stack:
        i = spop()
        oapp(i)
        nxt = lo[i] + 1
        for g in greater[i]:
            if lo[g] < nxt:
                lo[g] = nxt
            indeg[g] -= 1
            if indeg[g] == 0:
                sapp(g)
    hi = [n] * nn
    for i in order[::-1]:
        h = hi[i]
        for g in greater[i]:
            if hi[g] - 1 < h:
                h = hi[g] - 1
        hi[i] = h

    dom = [RANGE_MASK[a][b] for a, b in zip(lo, hi)]
    for i in range(nn):
        v = nums[pos + i]
        if v:
            dom[i] = 1 << (v - 1)
    init = [i for i, m in enumerate(dom) if not m & (m - 1)]

    peers, lines, line_bits, row_of, col_of = struct_for(n)
    full = (1 << n) - 1
    dirty_cache = _dirty_caches[n]
    pop_t = POP
    minv_t = MINV
    maxv_t = MAXV
    keep_gt = KEEP_GT
    keep_lt = KEEP_LT

    def propagate(dom, stack, dirty):
        # Queue of cells whose bound or singleton status just changed.
        # A domain shrink that moves neither bound nor makes the cell a
        # singleton cannot force anything, so such cells are not queued;
        # their lines are still marked dirty for the hidden-single scan.
        # The minv > 1 / maxv < n skips are safe because the DAG bounds
        # already exclude 1 from greater neighbours of a cell that can
        # be 1, and n from smaller neighbours of a cell that can be n.
        inq = bytearray(nn)
        for i in stack:
            inq[i] = 1
        spop = stack.pop
        sapp = stack.append
        while stack:
            i = spop()
            inq[i] = 0
            m = dom[i]
            if not m:
                return -1
            minv = minv_t[m]
            maxv = maxv_t[m]
            if minv == maxv:
                for peer in peers[i]:
                    mp = dom[peer]
                    if mp & m:
                        if mp == m:
                            return -1
                        dom[peer] = mp ^ m
                        dirty |= line_bits[peer]
                        if not inq[peer] and ((mp & -mp) == m
                                              or maxv_t[mp] == minv):
                            inq[peer] = 1
                            sapp(peer)
            if minv > 1:
                kg = keep_gt[minv]
                for g in greater[i]:
                    mg = dom[g]
                    ng = mg & kg
                    if ng != mg:
                        if not ng:
                            return -1
                        dom[g] = ng
                        dirty |= line_bits[g]
                        if not inq[g] and (ng & -ng) != (mg & -mg):
                            inq[g] = 1
                            sapp(g)
            if maxv < n:
                kl = keep_lt[maxv]
                for s in smaller[i]:
                    ms = dom[s]
                    ns = ms & kl
                    if ns != ms:
                        if not ns:
                            return -1
                        dom[s] = ns
                        dirty |= line_bits[s]
                        if not inq[s] and maxv_t[ns] != maxv_t[ms]:
                            inq[s] = 1
                            sapp(s)
        return dirty

    def hidden(dom, dirty):
        # Hidden singles, scanning only lines whose domains changed since
        # the last scan.  ones/twos are the values occurring in at least
        # one / at least two cells of the line; a value in ones but not
        # twos or the singleton mask fits in exactly one open cell.
        while dirty:
            scan = dirty
            dirty = 0
            assign = None
            scan_lines = dirty_cache.get(scan)
            if scan_lines is None:
                scan_lines = tuple(lines[li] for li in range(2 * n)
                                   if scan >> li & 1)
                dirty_cache[scan] = scan_lines
            for line in scan_lines:
                ones = 0
                twos = 0
                sing = 0
                for i in line:
                    m = dom[i]
                    twos |= ones & m
                    ones |= m
                    if not m & (m - 1):
                        sing |= m
                if ones != full:
                    return -1
                hid = ones & ~twos & ~sing
                while hid:
                    bit = hid & -hid
                    hid ^= bit
                    for i in line:
                        if dom[i] & bit:
                            # A conflicting second assignment to the same
                            # cell is caught when applying, below.
                            if assign is None:
                                assign = [(i, bit)]
                            else:
                                assign.append((i, bit))
                            break
            if not assign:
                break
            stack = []
            for i, bit in assign:
                if not dom[i] & bit:
                    return -1
                dom[i] = bit
                stack.append(i)
                dirty |= line_bits[i]
            dirty = propagate(dom, stack, dirty)
            if dirty < 0:
                return -1
        return dirty

    def search(dom, dirty):
        if hidden(dom, dirty) < 0:
            return None
        # Branch on a smallest-domain cell; among those prefer the one
        # with the most unsolved row/column peers, then the most
        # inequality neighbours.
        rowu = [0] * n
        colu = [0] * n
        cmin = 99
        cand = []
        for i, m in enumerate(dom):
            if m & (m - 1):
                rowu[row_of[i]] += 1
                colu[col_of[i]] += 1
                c = pop_t[m]
                if c < cmin:
                    cmin = c
                    cand = [i]
                elif c == cmin:
                    cand.append(i)
        if not cand:
            return dom
        best = cand[0]
        best_key = 99999
        for i in cand:
            key = neg_deg[i] - ((rowu[row_of[i]] + colu[col_of[i]]) << 1)
            if key < best_key:
                best_key = key
                best = i
        m = dom[best]
        while m:
            bit = m & -m
            m ^= bit
            nd = dom[:]
            nd[best] = bit
            d = propagate(nd, [best], line_bits[best])
            if d >= 0:
                r = search(nd, d)
                if r is not None:
                    return r
        return None

    dirty = propagate(dom, init, (1 << (2 * n)) - 1)
    if dirty < 0:
        return None, n, p
    return search(dom, dirty), n, p


def main():
    data = None
    out_path = None
    in_dir = environ.get("MAKEFUN_INPUT_DIR") or "/input"
    try:
        names = listdir(in_dir)
    except OSError:
        names = []
    for name in names:
        if name.endswith(".in"):
            with open(in_dir + "/" + name, "rb") as f:
                data = f.read()
            out_dir = environ.get("MAKEFUN_OUTPUT_DIR") or "/output"
            out_path = out_dir + "/" + name[:-3] + ".out"
            break
    if data is None:
        data = sys.stdin.buffer.read()

    nums = list(map(int, data.split()))
    pos = 1
    out_lines = []
    for _ in range(nums[0]):
        dom, n, pos = solve_puzzle(nums, pos)
        vals = [str(m.bit_length()) for m in dom]
        for r in range(n):
            out_lines.append(" ".join(vals[r * n:(r + 1) * n]))
    text = "\n".join(out_lines) + "\n"
    if out_path is not None:
        with open(out_path, "w") as f:
            f.write(text)
    else:
        sys.stdout.write(text)


if __name__ == "__main__":
    main()
