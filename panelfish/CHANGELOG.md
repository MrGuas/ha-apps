# Cambios

## 0.1.2

- Partida aparte para un segundo juego servido desde la misma carpeta (`/api/save/<nombre>`), con sus copias diarias. Si llega una partida más vieja que la guardada se rechaza, para que una pantalla atrasada no pise lo hecho en otra.

## 0.1.1

- Gastos pequeños del catálogo (`kind: fee`), como la comida de los peces: se
  cobran con `POST /api/fee`, solo restan monedas y se apuntan en el registro.

## 0.1.0

- Primera versión: sirve el juego, cobra las compras en PanelCoins, apunta cada
  compra y guarda una copia de la partida.
