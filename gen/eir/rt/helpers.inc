template <int L>
static inline bool operator==(const GsimWideT<L>& a, const GsimWideT<L>& b) {
  for (int i = 0; i < L; ++i) if (a.l[i] != b.l[i]) return false;
  return true;
}
template <int L>
static inline bool operator!=(const GsimWideT<L>& a, const GsimWideT<L>& b) {
  return !(a == b);
}

static inline uint64_t gs_mask(uint64_t v, int w) {
  if (w >= 64) return v;
  if (w <= 0) return 0;
  return v & ((1ULL << w) - 1ULL);
}
static inline uint64_t gs_sext(uint64_t v, int w) {
  if (w >= 64) return v;
  if (w <= 0) return 0;
  int s = 64 - w;
  return (uint64_t)((int64_t)(v << s) >> s);
}
static inline uint64_t gs_sar(uint64_t a, uint64_t b, int w) {
  int64_t sa = (int64_t)gs_sext(a, w);
  if (b >= 64) return gs_mask((uint64_t)(sa < 0 ? -1 : 0), w);
  return gs_mask((uint64_t)(sa >> (int)b), w);
}
static inline uint64_t gs_sdiv(uint64_t a, uint64_t b, int w) {
  int64_t sa = (int64_t)gs_sext(a, w);
  int64_t sb = (int64_t)gs_sext(b, w);
  if (sb == 0) return 0;
  if (sa == INT64_MIN && sb == -1) return gs_mask((uint64_t)sa, w);
  return gs_mask((uint64_t)(sa / sb), w);
}
static inline uint64_t gs_smod(uint64_t a, uint64_t b, int w) {
  int64_t sa = (int64_t)gs_sext(a, w);
  int64_t sb = (int64_t)gs_sext(b, w);
  if (sb == 0) return 0;
  if (sa == INT64_MIN && sb == -1) return 0;
  return gs_mask((uint64_t)(sa % sb), w);
}

static inline gs_u128 gs_m128(gs_u128 v, int w) {
  if (w >= 128) return v;
  if (w <= 0) return 0;
  return v & ((((gs_u128)1) << w) - 1);
}
static inline gs_u128 gs_sext128(gs_u128 v, int w) {
  if (w >= 128) return v;
  if (w <= 0) return 0;
  int s = 128 - w;
  return (gs_u128)(((gs_s128)(v << s)) >> s);
}
static inline gs_u128 gs_shl128(gs_u128 a, gs_u128 b, int w) {
  if (b >= 128) return 0;
  return gs_m128(a << (int)b, w);
}
static inline gs_u128 gs_shr128(gs_u128 a, gs_u128 b, int w) {
  if (b >= 128) return 0;
  return gs_m128(a >> (int)b, w);
}
static inline gs_u128 gs_sar128(gs_u128 a, gs_u128 b, int w) {
  gs_s128 sa = (gs_s128)gs_sext128(a, w);
  if (b >= 128) return gs_m128((gs_u128)(sa < 0 ? -1 : 0), w);
  return gs_m128((gs_u128)(sa >> (int)b), w);
}
static inline gs_u128 gs_udiv128(gs_u128 a, gs_u128 b, int w) {
  if (b == 0) return 0;
  return gs_m128(a / b, w);
}
static inline gs_u128 gs_umod128(gs_u128 a, gs_u128 b, int w) {
  if (b == 0) return 0;
  return gs_m128(a % b, w);
}
static inline gs_u128 gs_sdiv128(gs_u128 a, gs_u128 b, int w) {
  gs_s128 sa = (gs_s128)gs_sext128(a, w);
  gs_s128 sb = (gs_s128)gs_sext128(b, w);
  if (sb == 0) return 0;
  if (sa == (gs_s128)(((gs_u128)1) << 127) && sb == -1)
    return gs_m128((gs_u128)sa, w);
  return gs_m128((gs_u128)(sa / sb), w);
}
static inline gs_u128 gs_smod128(gs_u128 a, gs_u128 b, int w) {
  gs_s128 sa = (gs_s128)gs_sext128(a, w);
  gs_s128 sb = (gs_s128)gs_sext128(b, w);
  if (sb == 0) return 0;
  if (sa == (gs_s128)(((gs_u128)1) << 127) && sb == -1) return 0;
  return gs_m128((gs_u128)(sa % sb), w);
}
static inline gs_u128 gs_shl128_const(gs_u128 a, int n, int w) {
  if (n <= 0) return gs_m128(a, w);
  if (n >= 128) return 0;
  return gs_m128(a << n, w);
}
static inline gs_u128 gs_shr128_const(gs_u128 a, int n, int w) {
  if (n <= 0) return gs_m128(a, w);
  if (n >= 128) return 0;
  return gs_m128(a >> n, w);
}
static inline uint64_t gs_redand128(gs_u128 a, int w) {
  return gs_m128(a, w) == gs_m128(~(gs_u128)0, w) ? 1 : 0;
}
static inline uint64_t gs_redor128(gs_u128 a, int w) {
  return gs_m128(a, w) != 0 ? 1 : 0;
}
static inline uint64_t gs_redxor128(gs_u128 a, int w) {
  gs_u128 x = gs_m128(a, w);
  return (uint64_t)((__builtin_popcountll((uint64_t)x) +
                     __builtin_popcountll((uint64_t)(x >> 64))) & 1);
}

template <int L>
static inline GsimWideT<L> gs_w_zero() {
  GsimWideT<L> r;
  for (int i = 0; i < L; ++i) r.l[i] = 0;
  return r;
}
template <int L>
static inline GsimWideT<L> gs_w_ones() {
  GsimWideT<L> r;
  for (int i = 0; i < L; ++i) r.l[i] = ~0ULL;
  return r;
}
template <int L>
static inline GsimWideT<L> gs_w_from64(uint64_t x) {
  GsimWideT<L> r = gs_w_zero<L>();
  r.l[0] = x;
  return r;
}
template <int L>
static inline GsimWideT<L> gs_w_from128(gs_u128 x) {
  GsimWideT<L> r = gs_w_zero<L>();
  r.l[0] = (uint64_t)x;
  r.l[1] = (uint64_t)(x >> 64);
  return r;
}
template <int L>
static inline gs_u128 gs_w_to128(const GsimWideT<L>& x) {
  return (((gs_u128)x.l[1]) << 64) | (gs_u128)x.l[0];
}
static inline uint64_t gs_to_u64(uint64_t x) { return x; }
static inline uint64_t gs_to_u64(gs_u128 x) { return (uint64_t)x; }
template <int L>
static inline uint64_t gs_to_u64(const GsimWideT<L>& x) { return x.l[0]; }
static inline gs_u128 gs_to_u128(uint64_t x) { return (gs_u128)x; }
static inline gs_u128 gs_to_u128(gs_u128 x) { return x; }
template <int L>
static inline gs_u128 gs_to_u128(const GsimWideT<L>& x) { return gs_w_to128(x); }
template <int L, int M>
static inline GsimWideT<L> gs_w_resize(const GsimWideT<M>& x) {
  GsimWideT<L> r = gs_w_zero<L>();
  for (int i = 0; i < (L < M ? L : M); ++i) r.l[i] = x.l[i];
  return r;
}

template <int L>
static inline GsimWideT<L> gs_w_mask(GsimWideT<L> x, int w) {
  if (w <= 0) return gs_w_zero<L>();
  int full = w / 64;
  int rem = w % 64;
  for (int i = 0; i < L; ++i) {
    if (i < full) continue;
    if (i == full && rem > 0) x.l[i] &= ((1ULL << rem) - 1ULL);
    else x.l[i] = 0;
  }
  return x;
}
template <int L>
static inline bool gs_w_signbit(const GsimWideT<L>& x, int w) {
  if (w <= 0) return false;
  return ((x.l[(w - 1) / 64] >> ((w - 1) % 64)) & 1ULL) != 0;
}
template <int L>
static inline GsimWideT<L> gs_w_sext(GsimWideT<L> x, int w) {
  x = gs_w_mask(x, w);
  if (w <= 0 || w >= L * 64) return x;
  int li = (w - 1) / 64;
  int bi = (w - 1) % 64;
  if ((x.l[li] >> bi) & 1ULL) {
    if (bi < 63) x.l[li] |= (~0ULL) << (bi + 1);
    for (int i = li + 1; i < L; ++i) x.l[i] = ~0ULL;
  }
  return x;
}
template <int L>
static inline int gs_w_cmp_u(const GsimWideT<L>& a, const GsimWideT<L>& b) {
  for (int i = L - 1; i >= 0; --i) {
    if (a.l[i] != b.l[i]) return a.l[i] < b.l[i] ? -1 : 1;
  }
  return 0;
}
template <int L>
static inline int gs_w_cmp_s(const GsimWideT<L>& a, const GsimWideT<L>& b,
                             int wa, int wb) {
  GsimWideT<L> sa = gs_w_sext(a, wa);
  GsimWideT<L> sb = gs_w_sext(b, wb);
  bool na = (sa.l[L - 1] >> 63) & 1ULL;
  bool nb = (sb.l[L - 1] >> 63) & 1ULL;
  if (na != nb) return na ? -1 : 1;
  return gs_w_cmp_u(sa, sb);
}
template <int L>
static inline bool gs_w_nonzero(const GsimWideT<L>& a) {
  for (int i = 0; i < L; ++i) if (a.l[i]) return true;
  return false;
}
template <int L>
static inline GsimWideT<L> gs_w_add(const GsimWideT<L>& a, const GsimWideT<L>& b) {
  GsimWideT<L> r;
  uint64_t carry = 0;
  for (int i = 0; i < L; ++i) {
    gs_u128 s = (gs_u128)a.l[i] + b.l[i] + carry;
    r.l[i] = (uint64_t)s;
    carry = (uint64_t)(s >> 64);
  }
  return r;
}
template <int L>
static inline GsimWideT<L> gs_w_sub(const GsimWideT<L>& a, const GsimWideT<L>& b) {
  GsimWideT<L> r;
  uint64_t borrow = 0;
  for (int i = 0; i < L; ++i) {
    gs_u128 d = (gs_u128)a.l[i] - b.l[i] - borrow;
    r.l[i] = (uint64_t)d;
    borrow = (d >> 64) ? 1 : 0;
  }
  return r;
}
template <int L>
static inline GsimWideT<L> gs_w_and(const GsimWideT<L>& a, const GsimWideT<L>& b) {
  GsimWideT<L> r;
  for (int i = 0; i < L; ++i) r.l[i] = a.l[i] & b.l[i];
  return r;
}
template <int L>
static inline GsimWideT<L> gs_w_or(const GsimWideT<L>& a, const GsimWideT<L>& b) {
  GsimWideT<L> r;
  for (int i = 0; i < L; ++i) r.l[i] = a.l[i] | b.l[i];
  return r;
}
template <int L>
static inline GsimWideT<L> gs_w_xor(const GsimWideT<L>& a, const GsimWideT<L>& b) {
  GsimWideT<L> r;
  for (int i = 0; i < L; ++i) r.l[i] = a.l[i] ^ b.l[i];
  return r;
}
template <int L>
static inline GsimWideT<L> gs_w_not(const GsimWideT<L>& a) {
  GsimWideT<L> r;
  for (int i = 0; i < L; ++i) r.l[i] = ~a.l[i];
  return r;
}
template <int L>
static inline GsimWideT<L> gs_w_neg(const GsimWideT<L>& a) {
  return gs_w_sub(gs_w_zero<L>(), a);
}
template <int L>
static inline GsimWideT<L> gs_w_mul(const GsimWideT<L>& a, const GsimWideT<L>& b) {
  GsimWideT<L> r = gs_w_zero<L>();
  for (int i = 0; i < L; ++i) {
    uint64_t carry = 0;
    for (int j = 0; i + j < L; ++j) {
      gs_u128 cur = (gs_u128)a.l[i] * b.l[j] + r.l[i + j] + carry;
      r.l[i + j] = (uint64_t)cur;
      carry = (uint64_t)(cur >> 64);
    }
  }
  return r;
}
template <int L>
static inline uint64_t gs_w_shift_count(const GsimWideT<L>& b) {
  for (int i = 1; i < L; ++i) if (b.l[i]) return ~0ULL;
  return b.l[0];
}
template <int L>
static inline GsimWideT<L> gs_w_shl(const GsimWideT<L>& a, const GsimWideT<L>& b, int w) {
  uint64_t n = gs_w_shift_count(b);
  if (n >= (uint64_t)w) return gs_w_zero<L>();
  int ws = (int)(n / 64);
  int bs = (int)(n % 64);
  GsimWideT<L> r = gs_w_zero<L>();
  for (int i = 0; i < L; ++i) {
    int src = i - ws;
    uint64_t v = src >= 0 ? a.l[src] : 0;
    uint64_t lo = src >= 1 ? a.l[src - 1] : 0;
    r.l[i] = bs == 0 ? v : ((v << bs) | (lo >> (64 - bs)));
  }
  return gs_w_mask(r, w);
}
template <int L>
static inline GsimWideT<L> gs_w_shr(const GsimWideT<L>& a, const GsimWideT<L>& b, int w) {
  uint64_t n = gs_w_shift_count(b);
  if (n >= (uint64_t)w) return gs_w_zero<L>();
  int ws = (int)(n / 64);
  int bs = (int)(n % 64);
  GsimWideT<L> r = gs_w_zero<L>();
  for (int i = 0; i < L; ++i) {
    int src = i + ws;
    uint64_t v = src < L ? a.l[src] : 0;
    uint64_t hi = src + 1 < L ? a.l[src + 1] : 0;
    r.l[i] = bs == 0 ? v : ((v >> bs) | (hi << (64 - bs)));
  }
  return gs_w_mask(r, w);
}
template <int L>
static inline GsimWideT<L> gs_w_shl_const(const GsimWideT<L>& a, int n, int w) {
  if (n <= 0) return gs_w_mask(a, w);
  if (n >= w) return gs_w_zero<L>();
  return gs_w_shl(a, gs_w_from64<L>((uint64_t)n), w);
}
template <int L>
static inline GsimWideT<L> gs_w_shr_const(const GsimWideT<L>& a, int n, int w) {
  if (n <= 0) return gs_w_mask(a, w);
  if (n >= w) return gs_w_zero<L>();
  return gs_w_shr(a, gs_w_from64<L>((uint64_t)n), w);
}
template <int L>
static inline GsimWideT<L> gs_w_sar(const GsimWideT<L>& a, const GsimWideT<L>& b, int aw) {
  bool neg = gs_w_signbit(a, aw);
  uint64_t n = gs_w_shift_count(b);
  if (n >= (uint64_t)aw)
    return gs_w_mask(neg ? gs_w_ones<L>() : gs_w_zero<L>(), aw);
  GsimWideT<L> r = gs_w_shr(a, gs_w_from64<L>(n), aw);
  if (neg) {
    int start = (int)(aw - n);
    for (int p = start; p < aw; ++p)
      r.l[p / 64] |= (1ULL << (p % 64));
  }
  return gs_w_mask(r, aw);
}
static inline void gs_ws_shl1(uint64_t* r, int n) {
  uint64_t carry = 0;
  for (int i = 0; i < n; ++i) {
    uint64_t nc = r[i] >> 63;
    r[i] = (r[i] << 1) | carry;
    carry = nc;
  }
}
static inline int gs_ws_cmp(const uint64_t* a, const uint64_t* b, int n) {
  for (int i = n - 1; i >= 0; --i) {
    if (a[i] != b[i]) return a[i] < b[i] ? -1 : 1;
  }
  return 0;
}
static inline void gs_ws_sub(uint64_t* a, const uint64_t* b, int n) {
  uint64_t borrow = 0;
  for (int i = 0; i < n; ++i) {
    gs_u128 d = (gs_u128)a[i] - b[i] - borrow;
    a[i] = (uint64_t)d;
    borrow = (d >> 64) ? 1 : 0;
  }
}
template <int L>
static inline void gs_w_udivmod(const GsimWideT<L>& a, const GsimWideT<L>& b, int w,
                                GsimWideT<L>* q, GsimWideT<L>* m) {
  uint64_t r[L + 1];
  uint64_t bd[L + 1];
  for (int i = 0; i < L + 1; ++i) {
    r[i] = 0;
    bd[i] = i < L ? b.l[i] : 0;
  }
  GsimWideT<L> qq = gs_w_zero<L>();
  bool zero = true;
  for (int i = 0; i < L; ++i) if (b.l[i]) zero = false;
  if (!zero) {
    for (int i = w - 1; i >= 0; --i) {
      gs_ws_shl1(r, L + 1);
      if ((a.l[i / 64] >> (i % 64)) & 1ULL) r[0] |= 1ULL;
      if (gs_ws_cmp(r, bd, L + 1) >= 0) {
        gs_ws_sub(r, bd, L + 1);
        qq.l[i / 64] |= 1ULL << (i % 64);
      }
    }
  }
  if (q) *q = gs_w_mask(qq, w);
  if (m) {
    GsimWideT<L> rr;
    for (int i = 0; i < L; ++i) rr.l[i] = r[i];
    *m = gs_w_mask(rr, w);
  }
}
template <int L>
static inline GsimWideT<L> gs_w_udiv(const GsimWideT<L>& a, const GsimWideT<L>& b, int w) {
  GsimWideT<L> q;
  gs_w_udivmod(a, b, w, &q, nullptr);
  return q;
}
template <int L>
static inline GsimWideT<L> gs_w_umod(const GsimWideT<L>& a, const GsimWideT<L>& b, int w) {
  GsimWideT<L> m;
  gs_w_udivmod(a, b, w, nullptr, &m);
  return m;
}
template <int L>
static inline GsimWideT<L> gs_w_negmask(const GsimWideT<L>& a, int w) {
  return gs_w_mask(gs_w_neg(gs_w_mask(a, w)), w);
}
template <int L>
static inline GsimWideT<L> gs_w_sdiv(const GsimWideT<L>& a, const GsimWideT<L>& b, int w) {
  bool na = gs_w_signbit(a, w);
  bool nb = gs_w_signbit(b, w);
  GsimWideT<L> ma = na ? gs_w_negmask(a, w) : gs_w_mask(a, w);
  GsimWideT<L> mb = nb ? gs_w_negmask(b, w) : gs_w_mask(b, w);
  GsimWideT<L> q = gs_w_udiv(ma, mb, w);
  if (na != nb) q = gs_w_negmask(q, w);
  return gs_w_mask(q, w);
}
template <int L>
static inline GsimWideT<L> gs_w_smod(const GsimWideT<L>& a, const GsimWideT<L>& b, int w) {
  bool na = gs_w_signbit(a, w);
  bool nb = gs_w_signbit(b, w);
  GsimWideT<L> ma = na ? gs_w_negmask(a, w) : gs_w_mask(a, w);
  GsimWideT<L> mb = nb ? gs_w_negmask(b, w) : gs_w_mask(b, w);
  GsimWideT<L> m = gs_w_umod(ma, mb, w);
  if (na) m = gs_w_negmask(m, w);
  return gs_w_mask(m, w);
}
template <int L>
static inline uint64_t gs_w_redand(const GsimWideT<L>& a, int w) {
  return gs_w_cmp_u(gs_w_mask(a, w), gs_w_mask(gs_w_ones<L>(), w)) == 0 ? 1 : 0;
}
template <int L>
static inline uint64_t gs_w_redor(const GsimWideT<L>& a, int w) {
  return gs_w_nonzero(gs_w_mask(a, w)) ? 1 : 0;
}
template <int L>
static inline uint64_t gs_w_redxor(const GsimWideT<L>& a, int w) {
  GsimWideT<L> x = gs_w_mask(a, w);
  int p = 0;
  for (int i = 0; i < L; ++i)
    p ^= __builtin_popcountll(x.l[i]) & 1;
  return (uint64_t)p;
}

static std::string gs_fmt(const char* fmt, const uint64_t* vals,
                          const int* widths, const bool* sgns, int n) {
  std::string out;
  int ai = 0;
  for (const char* p = fmt; *p; ++p) {
    char c = *p;
    if (c == '\\') {
      ++p;
      if (!*p) break;
      char e = *p;
      switch (e) {
        case 'n': out.push_back('\n'); break;
        case 't': out.push_back('\t'); break;
        case 'r': out.push_back('\r'); break;
        case '\\': out.push_back('\\'); break;
        case '"': out.push_back('"'); break;
        default: out.push_back(e); break;
      }
      continue;
    }
    if (c != '%') { out.push_back(c); continue; }
    ++p;
    if (!*p) { out.push_back('%'); break; }
    char spec = *p;
    if (spec == '%') { out.push_back('%'); continue; }
    uint64_t val = (ai < n) ? vals[ai] : 0;
    int w = (ai < n) ? widths[ai] : 0;
    bool sgn = (ai < n) ? sgns[ai] : false;
    ++ai;
    char tmp[80];
    switch (spec) {
      case 'c': out.push_back((char)(val & 0xFF)); break;
      case 'd': case 'D':
        if (sgn) { snprintf(tmp, sizeof(tmp), "%lld", (long long)gs_sext(val, w)); }
        else { snprintf(tmp, sizeof(tmp), "%llu", (unsigned long long)val); }
        out += tmp; break;
      case 'x': case 'h':
        snprintf(tmp, sizeof(tmp), "%llx", (unsigned long long)val); out += tmp; break;
      case 'X': case 'H':
        snprintf(tmp, sizeof(tmp), "%llX", (unsigned long long)val); out += tmp; break;
      case 'b': case 'B':
        for (int i = w - 1; i >= 0; --i)
          out.push_back(((val >> i) & 1ULL) ? '1' : '0');
        break;
      case 'o': case 'O':
        snprintf(tmp, sizeof(tmp), "%llo", (unsigned long long)val); out += tmp; break;
      default:
        out += "<%"; out.push_back(spec); out += '>';
        break;
    }
  }
  return out;
}
