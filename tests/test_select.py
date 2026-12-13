import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "monitor"))
import slate_bench as B

def r(name, dec, pre, vram=6.0, alive=True, errors=None):
    return {"name": name, "decode_med": dec, "prefill": pre, "vram_peak_gib": vram,
            "alive": alive, "errors": errors or []}

ref = r("эталон", 23.5, 360)

# 1. кандидат быстрее и проходит -> выбирается он
s = B.select([ref, r("план balanced", 26.0, 390)])
assert s["chosen"] == "план balanced", s

# 2. два прошедших -> самый быстрый decode
s = B.select([ref, r("а", 25.0, 380), r("б", 27.0, 370)])
assert s["chosen"] == "б", s

# 3. быстрее по decode, но медленнее эталона по prefill (< 90%) -> не проходит
s = B.select([ref, r("медленный prefill", 30.0, 300)])
assert s["chosen"] == "эталон", s

# 4. decode ниже 95% эталона -> не проходит
s = B.select([ref, r("медленный decode", 22.0, 400)])
assert s["chosen"] == "эталон", s

# 5. VRAM за пределом карты -> не проходит (лимит считается от объёма: total минус 0.8 ГиБ)
limit = B.vram_limit_gib()
s = B.select([ref, r("впритык", 40.0, 400, vram=limit + 0.5)])
assert s["chosen"] == "эталон", s

# 5b. пик ровно на линии -> проходит (мгновенный отсчёт, допуск)
s = B.select([ref, r("налинии", 40.0, 400, vram=limit)])
assert s["chosen"] == "налинии", s

# 6. не жив / ошибки -> не проходит
s = B.select([ref, r("упал", 40.0, 400, alive=False), r("ошибка", 40.0, 400, errors=["decode: x"])])
assert s["chosen"] == "эталон", s

# 7. эталон не измерен (нет decode) -> критерии по эталону не применяются, но кандидат всё равно жив
s = B.select([r("эталон", None, None), r("план", 20.0, 300)])
assert s["chosen"] == "план", s
print("SELECT RULE OK")
