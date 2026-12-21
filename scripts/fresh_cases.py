"""Prospective synthetic populations. Engine-independent draws and ground truth."""

from dataclasses import dataclass

SEED = 37190413
DRAWS = 1000


@dataclass(frozen=True)
class Population:
    key: str
    title: str
    n: int
    difference: int
    # For rate scenarios specify both marginal rates through p and difference.
    p: int = 0
    shared: float = 0
    repeats: int = 1
    cap: int = 0
    loss: int = 0
    # The skew baseline and additive shock define the mean analytically.
    shock: int = 0
    probability: float = 0

    @property
    def truth(self):
        if self.loss > 5 or self.difference < (-10 if self.p else -15):
            return "harm"
        if self.loss == 5 or abs(self.difference) == (10 if self.p else 15):
            return "boundary"
        if self.difference > (10 if self.p else 15):
            return "benefit"
        return "equivalent"


FRESH = (
    Population("mid", "Kısmen ortak başarılar", 208, 23, 42, 0.22),
    Population("reverse", "Yüksek başlangıçtan düşüş", 192, -24, 79, 0.18),
    Population("paired", "Ortak zorluk, küçük artış", 256, 17, 36, 0.77),
    Population("ceiling", "Tavana yakın başarı", 144, 22, 73, 0.12),
    Population("near", "Sınırın bir puan altında", 224, 9, 31, 0.26),
    Population("limit", "Bağımlı sonuçlar, tam eşik", 210, -10, 68, 0.33),
    Population("repeat3", "Üç tekrarlı orta fark", 180, 21, 39, 0.35, 3),
    Population("similar", "Beş tekrarlı yakın oranlar", 300, 1, 62, 0.75, 5),
    Population("fast", "Sınırlı süre, çarpık kazanç", 192, 33, cap=120),
    Population("slow", "Sınırlı süre, çarpık kayıp", 231, -31, cap=120),
    Population("same", "Sınırlı süre, küçük fark", 245, 3, cap=120),
    Population("exact", "Sınırlı süre, tam eşik", 204, 15, cap=120),
    Population("cliff", "Binde altı ağır gecikme", 240, -18, shock=-7000, probability=0.006),
    Population("windfall", "Seyrek ve büyük hızlanma", 220, 19, shock=3500, probability=0.012),
    Population("break", "Çarpık süre ve kalite kaybı", 185, 37, loss=16),
    Population("unknown", "Belgesiz süre kontrolü", 192, 33),
)


def arrays(c, index):
    """Return A/B success, A/B seconds, B regression. No primary engine imports."""
    import numpy as np

    seed = np.random.SeedSequence([SEED, FRESH.index(c), index])
    rng = np.random.Generator(np.random.Philox(seed))
    shape = (c.n, c.repeats)
    if c.p:
        u, v, w = rng.random((3, *shape))
        return (
            u < c.p / 100,
            np.where(w < c.shared, u, v) < (c.p + c.difference) / 100,
            None,
            None,
            None,
        )
    base = c.difference - c.probability * c.shock
    # E[Beta(2,5)] = 2/7. The continuous noise has support [-10,25].
    delta = base + 35 * rng.beta(2, 5, shape) - 10
    delta += c.shock * (rng.random(shape) < c.probability)
    offset = rng.uniform(24, 44, shape)
    lost = rng.random(shape) < c.loss / 100
    return (
        np.ones(shape, dtype=bool),
        ~lost,
        offset + np.maximum(delta, 0),
        offset + np.maximum(-delta, 0),
        lost,
    )
