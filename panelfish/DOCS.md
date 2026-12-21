# PanelFish

## Qué hace

- **Sirve el acuario** en `http://<IP de Home Assistant>:8765`. Al ser siempre la
  misma dirección, el navegador conserva la partida.
- **Cobra las compras** en PanelCoins. El juego solo puede pedir «compra este
  artículo»; el precio y la semana en que se desbloquea se comprueban aquí, con el
  catálogo que viene del repositorio del juego. No existe ninguna operación que
  sume monedas, y el token de Home Assistant nunca llega al navegador.
- **Apunta cada compra** en `/data/compras.jsonl` y en el registro de Home
  Assistant (entidad del contador). El acuario se reconstruye a partir de ese
  registro, así que lo comprado no se pierde aunque se borre la partida.
- **Guarda una copia de la partida** en `/data/saves/` (la actual y una por día,
  30 días). Entra en las copias de seguridad de Home Assistant.

## Puesta en marcha

1. Crea en Home Assistant el contador del bote (por defecto
   `counter.panelcoins_acuario`).
2. Crea en GitHub un token *fine-grained* con acceso solo al repositorio del juego
   y permiso **Contents: Read-only**, y pégalo en **Token de GitHub**.
3. Arranca la App. Descarga el juego al arrancar y vuelve a comprobarlo cada
   30 minutos; solo baja los archivos que hayan cambiado.

## Semanas de la tienda

Cada artículo del catálogo tiene una semana de desbloqueo. La semana 1 es la de la
**Fecha de inicio** y cada lunes empieza la siguiente.

## Seguridad

La App escucha en la red local sin contraseña. Cualquiera en esa red puede ver el
saldo y comprar artículos ya desbloqueados, pero solo puede gastar el bote: no
puede aumentarlo ni tocar nada más de Home Assistant. Las escrituras lanzadas
desde otras páginas web se rechazan.

## API

| Método | Ruta | Qué hace |
| --- | --- | --- |
| `GET` | `/api/state` | Saldo, semana, catálogo y compras. |
| `POST` | `/api/buy` | `{"item": "fish:goby", "req": "<id único>"}`. Cobra y apunta la compra. |
| `POST` | `/api/fee` | `{"item": "fee:feed", "n": 1}`. Cobra un gasto pequeño del catálogo (solo resta). |
| `GET` / `POST` | `/api/save` | Lee o guarda la copia de la partida. |
| `POST` | `/api/sync` | Vuelve a comprobar el juego en GitHub. |

Los `POST` necesitan la cabecera `X-PanelFish: 1`.
