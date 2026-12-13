#!/usr/bin/env python3
import os
import random
import time
import sys

# Try to import rich for enhanced interface
try:
    from rich.console import Console
    from rich.progress import Progress, BarColumn, TextColumn, TimeRemainingColumn
    from rich.table import Table
    from rich import box
    from rich.text import Text
    _rich_available = True
except ImportError:
    _rich_available = False
    Console = None

# Create a console instance if rich is available
console = Console() if _rich_available else None

def clear_screen():
    """Clear the terminal screen in a cross‑platform way."""
    if os.name == 'nt':
        os.system('cls')
    elif sys.stdout.isatty() and os.getenv('TERM'):
        os.system('clear')
    elif sys.stdout.isatty():
        print("\033[2J\033[H", end="")

def draw_petri_dish(grid, day, total, clusters, avg_cluster_size, growth_rate, cluster_density, total_days):
    """Print a coloured grid and a status bar."""
    # Header
    if console:
        console.print("\n" + "=" * 50)
        console.print("[bold cyan]Petri Dish Simulation[/bold cyan]")
        console.print("=" * 50)
    else:
        print("\n" + "=" * 50)
        print("Petri Dish Simulation")
        print("=" * 50)

    # Grid representation
    for row in grid:
        if console:
            row_text = Text("|")
            for cell in row:
                if cell == 1:
                    row_text.append(" O ", style="bold green")
                elif cell == 2:
                    row_text.append(" @@ ", style="bold yellow")
                else:
                    row_text.append("   ")
            row_text.append("|")
            console.print(row_text)
        else:
            line = "|"
            for cell in row:
                if cell == 1:
                    line += " \033[1;32mO\033[0m "
                elif cell == 2:
                    line += " \033[1;33m@@\033[0m "
                else:
                    line += "   "
            line += "|"
            print(line)

    # Progress bar
    progress_bar_length = 40
    progress = min(100, (day / total_days) * 100) if total_days else 100
    filled = int(progress_bar_length * progress // 100)
    bar = "#" * filled + "-" * (progress_bar_length - filled)
    if console:
        console.print(f"\r[bold]Progress:[/bold] {bar} {progress:.0f}%,", end="\n")
    else:
        print(f"\rProgress: [{bar}] {progress:.0f}%,", end="\n")
    if console:
        console.print("\n")
    else:
        sys.stdout.flush()
    time.sleep(0.3)

    # Summary
    if console:
        console.print("=" * 50)
        console.print(f"[bold]Day:[/bold] {day}, [bold]Total Bacteria:[/bold] {total}")
        console.print("\033[1;32mO\033[0m = Single Bacteria, \033[1;33m@@\033[0m = Cluster")
        console.print(f"[bold]Clusters:[/bold] {len(clusters)}, [bold]Average Cluster Size:[/bold] {avg_cluster_size:.2f}")
        console.print(f"[bold]Growth Rate:[/bold] {growth_rate:.2f}")
        console.print(f"[bold]Cluster Density:[/bold] {cluster_density:.4f}")
        console.print("=" * 50)
    else:
        print("=" * 50)
        print(f"Day: {day}, Total Bacteria: {total}")
        print("\033[1;32mO\033[0m = Single Bacteria, \033[1;33m@@\033[0m = Cluster")
        print(f"Clusters: {len(clusters)}, Average Cluster Size: {avg_cluster_size:.2f}")
        print(f"Growth Rate: {growth_rate:.2f}")
        print(f"Cluster Density: {cluster_density:.4f}")
        print("=" * 50)

def plot_trend(data):
    """Print a simple ASCII trend plot."""
    if console:
        console.print("\n[bold]Growth Trend:[/bold]")
        if not data:
            return
        max_val = max(data)
        scale = 20
        for i, val in enumerate(data, 1):
            stars = '*' * int((val / max_val) * scale)
            console.print(f"Day {i:>2}: {stars}")
        console.print("=" * 20)
    else:
        print("\nGrowth Trend:")
        if not data:
            return
        max_val = max(data)
        scale = 20
        for i, val in enumerate(data, 1):
            stars = '*' * int((val / max_val) * scale)
            print(f"Day {i:>2}: {stars}")
        print("=" * 20)

def find_clusters(grid):
    """Return a list of cluster sizes (connected cells with value 2)."""
    clusters = []
    visited = [[False] * 20 for _ in range(20)]
    for y in range(20):
        for x in range(20):
            if grid[y][x] == 2 and not visited[y][x]:
                size = 0
                stack = [(x, y)]
                visited[y][x] = True
                while stack:
                    cx, cy = stack.pop()
                    size += 1
                    for dy in (-1, 0, 1):
                        for dx in (-1, 0, 1):
                            nx, ny = cx + dx, cy + dy
                            if 0 <= nx < 20 and 0 <= ny < 20:
                                if grid[ny][nx] == 2 and not visited[ny][nx]:
                                    visited[ny][nx] = True
                                    stack.append((nx, ny))
                clusters.append(size)
    return clusters

def simulate_growth(days=10):
    """Run the bacteria growth simulation."""
    grid = [[0] * 20 for _ in range(20)]

    # Seed initial bacteria
    for _ in range(5):
        x, y = random.randint(0, 19), random.randint(0, 19)
        grid[y][x] = 1

    total_bacteria_over_time = []
    previous_total = 0

    if console:
        progress = Progress(
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            TextColumn("{task.percentage:>3.0f}%"),
            TimeRemainingColumn(),
        )
        progress.start()
        task_id = progress.add_task("[cyan]Simulating...", total=days)

    for day in range(1, days + 1):
        clear_screen()
        total = sum(sum(row) for row in grid)
        total_bacteria_over_time.append(total)

        clusters = find_clusters(grid)
        avg_cluster_size = sum(clusters) / len(clusters) if clusters else 0
        growth_rate = (total - previous_total) / previous_total if previous_total else 0
        cluster_density = sum(clusters) / (20 * 20) if clusters else 0

        draw_petri_dish(grid, day, total, clusters, avg_cluster_size, growth_rate, cluster_density, days)

        # Growth logic: first determine new states for single bacteria
        new_grid = [[0] * 20 for _ in range(20)]
        for y in range(20):
            for x in range(20):
                if grid[y][x] == 1:
                    new_grid[y][x] = 2 if random.random() < 0.7 else 1
                elif grid[y][x] == 2:
                    new_grid[y][x] = 2

        # Spread from existing clusters
        for y in range(20):
            for x in range(20):
                if grid[y][x] == 2:
                    for dy in (-1, 0, 1):
                        for dx in (-1, 0, 1):
                            nx, ny = x + dx, y + dy
                            if 0 <= nx < 20 and 0 <= ny < 20 and grid[ny][nx] == 1:
                                new_grid[ny][nx] = 2

        # Add new bacteria randomly
        for _ in range(2):
            x, y = random.randint(0, 19), random.randint(0, 19)
            if new_grid[y][x] == 0:
                new_grid[y][x] = 1

        grid = new_grid
        previous_total = total

        if console:
            progress.update(task_id, advance=1)

        time.sleep(1)

    if console:
        progress.stop()

    # Recompute metrics for final state
    total = sum(sum(row) for row in grid)
    clusters = find_clusters(grid)
    avg_cluster_size = sum(clusters) / len(clusters) if clusters else 0
    cluster_density = sum(clusters) / (20 * 20) if clusters else 0
    growth_rate = (total - previous_total) / previous_total if previous_total else 0

    # Final summary
    if console:
        console.print("\n[bold]Simulation complete![/bold]")
        console.print("=" * 50)
        console.print(f"[bold]Final Day:[/bold] {days}, [bold]Final Total Bacteria:[/bold] {total}")
        console.print(f"[bold]Clusters:[/bold] {len(clusters)}, [bold]Average Cluster Size:[/bold] {avg_cluster_size:.2f}")
        console.print(f"[bold]Growth Rate:[/bold] {growth_rate:.2f}")
        console.print(f"[bold]Cluster Density:[/bold] {cluster_density:.4f}")
        console.print("=" * 50)
    else:
        print("\nSimulation complete!")
        print("=" * 50)
        print(f"Final Day: {days}, Final Total Bacteria: {total}")
        print(f"Clusters: {len(clusters)}, Average Cluster Size: {avg_cluster_size:.2f}")
        print(f"Growth Rate: {growth_rate:.2f}")
        print(f"Cluster Density: {cluster_density:.4f}")
        print("=" * 50)

    plot_trend(total_bacteria_over_time)

# Positive integer validator for argparse
def positive_int(value):
    iv = int(value)
    if iv <= 0:
        import argparse
        raise argparse.ArgumentTypeError("Number of days must be a positive integer")
    return iv

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Bacteria Growth Simulation")
    parser.add_argument(
        "-d", "--days",
        type=positive_int,
        default=10,
        help="Number of days to simulate (default 10)",
    )
    args = parser.parse_args()
    simulate_growth(days=args.days)
