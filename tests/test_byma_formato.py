"""El formato de BYMA de diciembre 2026: plazo en daysToMaturity, tasa en
vwap / trade / settlementPrice, y cauciones en dólares mezcladas."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import caucion_alerta as ca  # noqa: E402


def fila(sym, under, ccy, dias, vwap=0.0, trade=0.0, settle=0.0):
    return {"symbol": sym, "underlyingSymbol": under, "denominationCcy": ccy,
            "daysToMaturity": dias, "vwap": vwap, "trade": trade,
            "settlementPrice": settle, "closingPrice": 0.0}


class FormatoNuevo(unittest.TestCase):
    def test_plazo_desde_days_to_maturity(self):
        self.assertEqual(ca.normalize_term({"daysToMaturity": 7}), 7)

    def test_tasa_desde_vwap_en_fraccion(self):
        self.assertEqual(ca.normalize_tna({"vwap": 0.3125, "trade": 0.30}), 31.25)

    def test_tasa_desde_trade_si_no_hubo_vwap(self):
        self.assertEqual(ca.normalize_tna({"vwap": 0.0, "trade": 0.29}), 29.0)

    def test_tasa_desde_settlement_en_porcentaje(self):
        self.assertEqual(ca.normalize_tna({"vwap": 0.0, "trade": 0.0, "settlementPrice": 30.5}), 30.5)

    def test_descarta_cauciones_en_dolares(self):
        rows = [
            fila("CABLE-1512-U-CT-EXT", "CABLE", "EXT", 1, vwap=0.038),
            fila("PESOS-1512-U-CT-ARS", "PESOS", "ARS", 1, vwap=0.30),
            fila("PESOS-2112-U-CT-ARS", "PESOS", "ARS", 7, vwap=0.31),
        ]
        r = ca.parse_rates(rows, [1, 7, 30])
        self.assertEqual(r["1D"], 30.0)
        self.assertEqual(r["7D"], 31.0)
        self.assertIsNone(r["30D"])

    def test_solo_dolares_no_da_tasa(self):
        rows = [fila("CABLE-1512-U-CT-EXT", "CABLE", "EXT", 1, vwap=0.038)]
        self.assertIsNone(ca.parse_rates(rows, [1])["1D"])

    def test_formato_viejo_sigue_andando(self):
        self.assertEqual(ca.parse_rates([{"plazo": 1, "tna": 25}], [1])["1D"], 25)


if __name__ == "__main__":
    unittest.main()
