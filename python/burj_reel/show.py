"""Burj Khalifa · New Year"""
from dubai import Burj, Fountain

burj = Burj(height=828)
lake = Fountain(jets=138)
gold = "#FFC46B"
ice = "#9AD8FF"

lake.wave(at=1.0)
burj.countdown(3, at=4)

burj.chase(gold, at=7)
burj.fans("#FFFFFF", at=9.5)
lake.sway(at=10)
burj.spiral("#FF3B30", at=12.5)
burj.waterfall(gold, at=15.5)
lake.shoot(at=16)
burj.crown("#34E27A", at=19)

for beat in range(3):
    burj.fans(ice, at=22 + beat)

lake.shoot(at=24.5)
burj.finale(at=25)

burj.render(seconds=32)
