# Portafolio descorrelacionado de 5 sistemas en futuros

Basado en el vídeo de Rubén Martínez *"Mis resultados en Interactive Brokers con
las últimas caídas"* (30-nov-2026, https://youtu.be/moGmHAJ-2Qs).

## Qué dice el vídeo (y qué no)

**Lo que muestra:** una cuenta real de IBKR con 5 estrategias automáticas en
futuros de S&P 500, Nasdaq, petróleo, gas natural y oro, largos y cortos. En
un mes y medio en el que el QQQ cayó ~20% y el SPY ~12%, el portafolio hizo
**+5,33%**.

| Mercado | Resultado acumulado |
|---|---|
| Petróleo (CL) | +8,17% |
| Gas natural (NG, 2 contratos por el roll) | +2,61% + 0,62% |
| Nasdaq micro (MNQ) | +1,18% ("alguna reversión") |
| Oro (GC) | −0,61% |
| S&P 500 (ES) | −6,51% |

**Los principios que defiende:**
1. Diversificar por **ineficiencia**, no solo por activo: cada sistema explota
   una razón de ser distinta.
2. Incluir activos que poco tienen que ver con los índices (energía, metales).
3. **La liquidez es una posición.** No hace falta ponerse corto cuando caen los
   índices: basta con no estar dentro. Mejor un 15% con poca exposición que un
   15% expuesto todo el tiempo.
4. Estar dentro **solo lo que dura el movimiento** (horas o días), y salir.
5. Filtrar mucho las entradas para que haya días sin operaciones.

**Lo que no da:** ni una sola regla de entrada o salida, ni el tamaño de
posición, ni el histórico más allá de ese mes y medio. Las reglas están detrás
del programa de pago que se anuncia al final. Además, un mes y medio es una
muestra muy pequeña: con 5 sistemas, un +5% en 6 semanas es compatible tanto
con una ventaja real como con suerte. Y fíjate en que el sistema del S&P **perdió**
un 6,5% en la caída: la descorrelación vino de la energía, no de los índices.

Por eso, abajo van **reglas propias** que aplican esos principios. No son las
del autor. Son un punto de partida concreto que se puede medir.

## Las 5 reglas

Datos diarios. Señal al cierre, entrada en la **apertura del día siguiente**.
Stop en múltiplos de ATR(14) desde el precio de entrada. Cada sistema tiene
además un stop por tiempo, para limitar la exposición.

| # | Sistema | Ineficiencia | Entrada | Salida | Stop | Tiempo máx. |
|---|---|---|---|---|---|---|
| 1 | **ES reversión** | Sobrerreacción a corto plazo en tendencia alcista | Largo si cierre > SMA200 y RSI(2) < 10 | Cierre > máximo de ayer | 2,5 ATR | 5 días |
| 2 | **NQ reversión** | La misma, en ambos sentidos según el régimen | Largo: > SMA200 y RSI(2) < 5. Corto: < SMA200 y RSI(2) > 95 | Cruce de SMA5 | 2 ATR | 5 días |
| 3 | **CL ruptura** | El petróleo hace tendencias cuando se expande la volatilidad (shocks de oferta) | Largo/corto si rompe máx./mín. de 20 días **y** ATR14 > su media de 50 | Mín./máx. de 10 días contrario | 2 ATR | 30 días |
| 4 | **NG momentum** | Decaimiento por contango (sesgo corto) y prima de invierno | Corto: < SMA50 y rompe mín. de 10 días. Largo **solo oct–ene**: > SMA50 y rompe máx. de 10 días | Máx./mín. de 5 días contrario | 2 ATR | 20 días |
| 5 | **GC retroceso** | Compra de retrocesos en tendencia (refugio) | Largo si cierre > SMA100, SMA100 subiendo (vs hace 20 días) y cierre < mín. de 5 días | Cierre > máx. de 5 días | 2 ATR | 10 días |

Por qué se combinan: dos sistemas de reversión de muy corto plazo en índices
(casi siempre en liquidez), dos de tendencia/momentum en energía (los que
ganan cuando hay pánico y movimientos grandes) y uno de oro. Los índices
quedan fuera en régimen bajista, salvo el corto de reversión del NQ, que es
justo lo que el vídeo dice: *a veces basta con estar en liquidez*.

## Tamaño de posición y riesgo

- Cada operación arriesga **0,5% del capital** hasta el stop:
  `contratos = (0,005 × capital) / (stop_en_puntos × valor_del_punto)`.
- Usa **micros** para poder dimensionar con cuentas pequeñas: MES, MNQ, MCL,
  MGC (y QG, el mini de gas natural, porque el NG completo mueve mucho).
- Con los 5 sistemas a la vez, el riesgo máximo abierto es del 2,5%.
- **Apaga un sistema** si su drawdown supera 2 veces el máximo histórico del
  backtest, o si tras 30 operaciones reales su resultado medio queda por debajo
  de la mitad del del backtest.

## Cómo validarlo antes de arriesgar dinero

```bash
pip install -r requirements.txt
python -m strategies.backtest                     # desde 2008, Yahoo Finance
python -m strategies.backtest --trades trades.csv # además exporta cada operación
```

El script imprime, por sistema y para el portafolio: CAGR, volatilidad, Sharpe,
drawdown máximo, **% del tiempo en el mercado**, número de operaciones y %
de acierto. También muestra la correlación diaria entre sistemas y con el SPY,
el resultado **antes y después de 2018** (las reglas no se reoptimizan:
si solo funciona antes, es sobreajuste), y qué hizo el portafolio en **cada
caída del SPY de más del 10%**. Esa última tabla es la que de verdad pone a prueba
lo que afirma el vídeo.

Criterios para pasar a real, en este orden:
1. Correlación diaria del portafolio con el SPY < 0,3.
2. Resultado positivo en la mayoría de las caídas del SPY > 10%.
3. Sharpe > 0,7 en ambos tramos (antes y después de 2018), con costes incluidos.
4. Ningún sistema aporta más del 50% del beneficio total.
5. Tres meses en **papel en IBKR** con resultados dentro del rango del backtest.

Limitaciones del backtest: los futuros continuos de Yahoo (`ES=F`, etc.) no
están ajustados por el roll, así que el día del cambio de contrato hay saltos
falsos, sobre todo en CL y NG. Para decidir con dinero real, vuelve a correrlo
con datos ajustados (IBKR, Norgate, CSI). Los costes que se aplican son una
estimación (1,5–5 pb por lado según el mercado).

## Próximo paso: automatizar

Cuando pase la validación, la ejecución en IBKR se hace con `ib_async` sobre
TWS/IB Gateway: un proceso que corre después del cierre, calcula las señales
con este mismo código y deja órdenes MOO (*market on open*) con su stop
adjunto. Jarvis (`jarvis/skills/trading.py`) sigue sin colocar órdenes a
propósito. El adaptador de bróker es un paso aparte y deliberado.

*No es asesoramiento financiero. Los futuros están apalancados y se puede
perder más que el depósito.*
