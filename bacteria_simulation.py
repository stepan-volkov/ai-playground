#!/usr/bin/env python3
import time
import random
import os
import sys

def clear_screen():
    os.system('cls' if os.name == 'nt' else 'clear')

def draw_petri_dish(bacteria_grid, day, total_bacteria):
    # Draw the petri dish with larger clusters
    print("\n" + "=" * 40)
    print("Petri Dish Simulation")
    print("=" * 40)
    
    # Create a grid with larger cluster symbols
    for row in bacteria_grid:
        line = "|"
        for cell in row:
            if cell == 1:
                line += " O "  # Single bacteria
            elif cell == 2:
                # Represent clusters with a larger symbol (e.g., @@)
                line += " @@ "
            else:
                line += "   "  # Empty
        line += "|"
        print(line)
    
    # Add a legend and summary
    print("=" * 40)
    print(f"Day: {day}, Total Bacteria: {total_bacteria}")
    print("Legend: O = Single Bacteria, @@ = Cluster")
    
    # Count clusters and their sizes
    clusters = []
    for y in range(20):
        for x in range(20):
            if bacteria_grid[y][x] == 2:
                # Find connected clusters
                cluster_size = 1
                stack = [(x, y)]
                visited = set()
                visited.add((x, y))
                
                while stack:
                    cx, cy = stack.pop()
                    for dy in [-1, 0, 1]:
                        for dx in [-1, 0, 1]:
                            if dx == 0 and dy == 0:
                                continue
                            nx, ny = cx + dx, cy + dy
                            if 0 <= nx < 20 and 0 <= ny < 20 and bacteria_grid[ny][nx] == 2 and (nx, ny) not in visited:
                                visited.add((nx, ny))
                                stack.append((nx, ny))
                                cluster_size += 1
                clusters.append(cluster_size)
    
    print(f"Clusters: {len(clusters)}, Average Cluster Size: {sum(clusters) / len(clusters) if clusters else 0}")
    print("=" * 40)

def simulate_growth():
    # Initialize the petri dish with some bacteria
    global bacteria_grid
    bacteria_grid = [[0 for _ in range(20)] for _ in range(20)]
    # Place a few bacteria at random positions
    for _ in range(5):
        x = random.randint(0, 19)
        y = random.randint(0, 19)
        bacteria_grid[y][x] = 1
    
    for day in range(1, 4):  # Simulate 3 days for testing
        clear_screen()
        total_bacteria = sum(sum(row) for row in bacteria_grid)
        draw_petri_dish(bacteria_grid, day, total_bacteria)
        
        # Simulate growth: each bacteria has a chance to grow or form a cluster
        new_grid = [[0 for _ in range(20)] for _ in range(20)]
        
        for y in range(20):
            for x in range(20):
                if bacteria_grid[y][x] == 1:
                    # 70% chance to grow into a cluster
                    if random.random() < 0.7:
                        new_grid[y][x] = 2  # Cluster
                    else:
                        # 30% chance to stay as single bacteria
                        new_grid[y][x] = 1
                elif bacteria_grid[y][x] == 2:
                    # Clusters can grow into larger clusters
                    new_grid[y][x] = 2  # Keep cluster
                    # Spread to adjacent single bacteria
                    for dy in [-1, 0, 1]:
                        for dx in [-1, 0, 1]:
                            nx, ny = x + dx, y + dy
                            if 0 <= nx < 20 and 0 <= ny < 20 and bacteria_grid[ny][nx] == 1:
                                new_grid[ny][nx] = 2
        
        # Add new bacteria randomly
        for _ in range(2):
            x = random.randint(0, 19)
            y = random.randint(0, 19)
            if new_grid[y][x] == 0:
                new_grid[y][x] = 1
        
        bacteria_grid = new_grid
        time.sleep(1)  # Pause for 1 second between days

if __name__ == "__main__":
    day = 1
    simulate_growth()
    print("Simulation complete!")