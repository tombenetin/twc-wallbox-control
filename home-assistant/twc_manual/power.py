from math import floor,isfinite
from statistics import median

def target(v, samples, previous, cap, low):
    volts=[v['voltage'+k+'_v'] for k in 'ABC']
    amps=[v['current'+k+'_a'] for k in 'ABC']
    if not all(type(x) in (float,int) and 200<=x<=253 for x in volts):
        raise ValueError('Chýba napätie fázy')
    if not all(type(x) in (float,int) and 1<=x<=16 for x in amps) or max(amps)-min(amps)>1:
        raise ValueError('Nesymetrické nabíjanie')
    if not samples or not all(isfinite(x) and abs(x)<50000 for x in samples):
        raise ValueError('Neplatný výkon siete')
    grid=max(median(samples),samples[-1])
    budget=sum(u*i for u,i in zip(volts,amps))-grid-300
    a=floor(budget/sum(volts))
    if a<6:
        return (6 if low else None),True
    if previous and a>previous:
        a=min(previous+1,max(previous,floor((budget-300)/sum(volts))))
    return min(a,cap,16),False
