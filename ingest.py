from common import store_rows
import math
def observations(rows):
    return store_rows([r for r in rows if math.isfinite(float(r[2]))])
