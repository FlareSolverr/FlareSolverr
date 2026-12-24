"""Finds and clicks the checkbox of a Cloudflare Turnstile widget.

The widget is an iframe inside a closed shadow root, so Selenium can't reach it, and the checkbox is only
added once the automatic checks are over, which takes from a few seconds to more than 15.
"""
import json
import logging
import time
from random import uniform

import requests
from selenium.webdriver.chrome.webdriver import WebDriver
from websockets.sync.client import connect

WIDGET_HOST = 'challenges.cloudflare.com'
CDP_TIMEOUT = 3


def _walk(node: dict):
    yield node
    for child in node.get('children', []) + node.get('shadowRoots', []):
        yield from _walk(child)
    if 'contentDocument' in node:
        yield from _walk(node['contentDocument'])


def _attributes(node: dict) -> dict:
    attributes = node.get('attributes', [])
    return dict(zip(attributes[::2], attributes[1::2]))


def _find_checkbox(root: dict) -> dict | None:
    for node in _walk(root):
        if node['nodeName'] == 'INPUT' and _attributes(node).get('type') == 'checkbox':
            return node
    return None


def _find_widgets(driver: WebDriver) -> list:
    root = driver.execute_cdp_cmd('DOM.getDocument', {'depth': -1, 'pierce': True})['root']
    return [node for node in _walk(root)
            if node['nodeName'] == 'IFRAME' and WIDGET_HOST in _attributes(node).get('src', '')]


def _content_box(cdp, node: dict) -> list:
    return cdp('DOM.getBoxModel', {'backendNodeId': node['backendNodeId']})['model']['content']


def _checkbox_position(driver: WebDriver, widget: dict) -> tuple | None:
    """Returns the center of the checkbox in the viewport, or None if the widget is not showing one."""
    if 'contentDocument' in widget:
        # the iframe shares the process of the page
        checkbox = _find_checkbox(widget['contentDocument'])
        if checkbox is None:
            return None
        driver.execute_cdp_cmd('DOM.scrollIntoViewIfNeeded', {'backendNodeId': checkbox['backendNodeId']})
        box = _content_box(driver.execute_cdp_cmd, checkbox)
        return (box[0] + box[4]) / 2, (box[1] + box[5]) / 2

    # the iframe has its own process, so it has to be inspected through its own DevTools target
    address = driver.capabilities['goog:chromeOptions']['debuggerAddress']
    targets = requests.get(f'http://{address}/json/list', timeout=CDP_TIMEOUT).json()
    url = next((t['webSocketDebuggerUrl'] for t in targets if t['id'] == widget.get('frameId')), None)
    if url is None:
        return None
    with connect(url, open_timeout=CDP_TIMEOUT, close_timeout=1, max_size=None, proxy=None) as websocket:
        def cdp(method: str, params: dict) -> dict:
            websocket.send(json.dumps({'id': 1, 'method': method, 'params': params}))
            while True:
                message = json.loads(websocket.recv(timeout=CDP_TIMEOUT))
                if message.get('id') == 1:
                    return message['result']

        checkbox = _find_checkbox(cdp('DOM.getDocument', {'depth': -1, 'pierce': True})['root'])
        if checkbox is None:
            return None
        box = _content_box(cdp, checkbox)
    driver.execute_cdp_cmd('DOM.scrollIntoViewIfNeeded', {'backendNodeId': widget['backendNodeId']})
    frame = _content_box(driver.execute_cdp_cmd, widget)
    return frame[0] + (box[0] + box[4]) / 2, frame[1] + (box[1] + box[5]) / 2


def _click(driver: WebDriver, x: float, y: float):
    def mouse(event: str, to_x: float, to_y: float, **params):
        driver.execute_cdp_cmd('Input.dispatchMouseEvent', {'type': event, 'x': to_x, 'y': to_y, **params})

    steps = 8
    for step in range(steps, -1, -1):
        mouse('mouseMoved', x + 100 * step / steps, y + 30 * step / steps)
        time.sleep(uniform(0.01, 0.04))
    mouse('mousePressed', x, y, button='left', clickCount=1)
    time.sleep(uniform(0.05, 0.12))
    mouse('mouseReleased', x, y, button='left', clickCount=1)


def click_checkbox(driver: WebDriver, timeout: float = 20) -> bool:
    """Waits for the checkbox and clicks it. Returns True only if the click was dispatched."""
    widget_found = False
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            widgets = _find_widgets(driver)
            if not widgets:
                break
            for widget in widgets:
                position = _checkbox_position(driver, widget)
                # only once the widget has been inspected without errors
                widget_found = True
                if position is not None:
                    time.sleep(uniform(0.5, 1))
                    _click(driver, position[0] + uniform(-3, 3), position[1] + uniform(-3, 3))
                    logging.debug('Turnstile checkbox clicked')
                    # leave some time for the widget to validate the click
                    time.sleep(uniform(3, 4))
                    return True
        except Exception as e:
            # the widget reloads itself, so its nodes can disappear at any time
            logging.debug('Unable to inspect the Turnstile widget: %s', str(e).split('\n')[0])
        time.sleep(0.5)
    if widget_found:
        logging.debug('The Turnstile widget is not showing a checkbox')
    return False
