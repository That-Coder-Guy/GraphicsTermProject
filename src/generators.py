import os
import re
import subprocess
from xml.etree import ElementTree

import numpy
from PIL import Image


# Global Variables
markov_engine_directory = "third_party/MarkovJunior/bin"
model_name = "BackroomsSingleFloor"
grammar_file = f"src/grammars/{model_name}.xml"
grammar_base_size = 121

# Grammar symbols and the project symbols they become.
# H is hallway, R is room, D is door and P is pillar. Any symbol not listed becomes wall.
symbol_map = {"F": "H", "K": "H", "J": "H",
              "C": "R", "E": "R", "U": "R",
              "O": "D", "P": "P"}


# Functions

def generate_dfs(size, seed):
    """Carve a maze into a size by size grid with a random depth first search."""
    random_generator = numpy.random.default_rng(seed)
    grid = numpy.full((size, size), ord("W"), dtype=numpy.uint8)
    
    start = (1, 1)
    grid[start] = ord("H")
    stack = [start]
    moves = [(0, 2), (0, -2), (2, 0), (-2, 0)]

    while stack:
        y, x = stack[-1]
        # Find the neighbours that are still wall and inside the border
        options = []
        for step_y, step_x in moves:
            next_y, next_x = y + step_y, x + step_x
            inside = 1 <= next_y <= size - 2 and 1 <= next_x <= size - 2
            if inside and grid[next_y, next_x] == ord("W"):
                options.append((step_y, step_x))

        # If a dead end is detected, step back to the previous cell
        if not options:
            stack.pop()
            continue

        # Pick a random neighbour, carve through the wall to it and continue from there
        step_y, step_x = options[random_generator.integers(len(options))]
        grid[y + step_y // 2, x + step_x // 2] = ord("H")
        grid[y + step_y, x + step_x] = ord("H")
        stack.append((y + step_y, x + step_x))

    return grid


def read_palette():
    """Read the engine's palette file and return a lookup from each RGB color to its symbol."""
    colors = ElementTree.parse(f"{markov_engine_directory}/resources/palette.xml").getroot()
    return {tuple(bytes.fromhex(color.get("value"))): color.get("symbol") for color in colors}


def scale_grammar(size):
    """Return the grammar text with its step counts scaled to the grid size."""
    text = open(grammar_file, encoding="utf-8").read()
    if size == grammar_base_size:
        return text
    # A bigger grid needs more rooms, hallways and pillars to look as full,
    # so every step count grows with the grid's area
    area_factor = (size / grammar_base_size) ** 2

    def scale_steps(match):
        """Scale one step count and keep at least one step."""
        steps = max(1, round(int(match.group(2)) * area_factor))
        return match.group(1) + str(steps) + match.group(3)

    # Find the steps value of every one block in the grammar and scale it
    return re.sub(r'(<one[^>]*?steps=")(\d+)(")', scale_steps, text)


def run_markov_engine(size, seed):
    """Run the grammar once and return the grid of symbols the engine made."""
    # Put the scaled grammar in the engine's models folder
    with open(f"{markov_engine_directory}/models/{model_name}.xml", "w", encoding="utf-8") as file:
        file.write(scale_grammar(size))
    # Tell the engine to make one map of this size and seed, with one pixel per cell
    with open(f"{markov_engine_directory}/models.xml", "w") as file:
        file.write(f'<models><model name="{model_name}" size="{size}" amount="1" '
                   f'seeds="{seed}" pixelsize="1"/></models>')
    engine_executable = f"{markov_engine_directory}/MarkovJunior.exe"
    if not os.path.exists(engine_executable):
        raise SystemExit("MarkovJunior is not built. Follow the setup commands under Requirements in README.md.")
    # The engine runs inside its own folder, so it is started with its full path
    subprocess.run([os.path.abspath(engine_executable)], cwd=markov_engine_directory, check=True, stdout=subprocess.DEVNULL)

    # The engine saves the map as an image, so turn each pixel's color back into its symbol
    image_path = f"{markov_engine_directory}/output/{model_name}_{seed}.png"
    pixels = numpy.array(Image.open(image_path).convert("RGB"))
    engine_grid = numpy.zeros(pixels.shape[:2], dtype=numpy.uint8)
    for color, symbol in read_palette().items():
        engine_grid[(pixels == color).all(axis=2)] = ord(symbol)
    return engine_grid


def convert_to_project_grid(engine_grid):
    """Turn the grammar's symbols into the project's wall, hallway, room, door and pillar symbols."""
    # Make a lookup table with one entry for every character code, then convert all cells at once
    translation = numpy.full(256, ord("W"), dtype=numpy.uint8)
    for engine_symbol, project_symbol in symbol_map.items():
        translation[ord(engine_symbol)] = ord(project_symbol)
    grid = translation[engine_grid]

    # Get the four neighbours of every cell. The padding makes everything outside the map count as wall.
    padded = numpy.pad(engine_grid, 1, constant_values=ord("W"))
    up, down = padded[:-2, 1:-1], padded[2:, 1:-1]
    left, right = padded[1:-1, :-2], padded[1:-1, 2:]

    # A lamp hides the floor under it, so guess what that floor was.
    # A lamp that touches a hallway or sits between two walls becomes hallway. Any other lamp becomes room.
    is_lamp = engine_grid == ord("L")
    hall, wall = ord("F"), ord("W")
    touches_hall = (up == hall) | (down == hall) | (left == hall) | (right == hall)
    in_gap = ((left == wall) & (right == wall)) | ((up == wall) & (down == wall))
    grid[is_lamp & (touches_hall | in_gap)] = ord("H")
    grid[is_lamp & ~(touches_hall | in_gap)] = ord("R")
    return grid


def generate_markov(size, seed):
    """Run the MarkovJunior grammar and return the map grid and the cells with lamps."""
    engine_grid = run_markov_engine(size, seed)
    return convert_to_project_grid(engine_grid), numpy.argwhere(engine_grid == ord("L"))
