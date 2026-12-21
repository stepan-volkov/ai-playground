// HUD (Heads-Up Display) for Solar System Simulation
// Controls and status information overlay

// FPS counter update
function updateFPS() {
    const fps = performance.now();
    const delta = fps - lastFpsTime;
    if (delta >= 1000) {
        const fpsValue = Math.round(1000 / delta);
        document.getElementById('fps').textContent = fpsValue;
        document.getElementById('fps-counter').textContent = `FPS: ${fpsValue}`;
        lastFpsTime = fps;
    }
}

// Sim time update
function updateSimTime(simTime) {
    document.getElementById('sim-time').textContent = simTime.toFixed(2);
}

// Play/Pause toggle
function togglePlayPause(isPaused) {
    const btn = document.getElementById('play-pause');
    btn.textContent = isPaused ? 'Play' : 'Pause';
    return isPaused;
}

// Reset simulation
function resetSimulation() {
    const simTime = document.getElementById('sim-time');
    simTime.textContent = '0.00';
}

// Initialize HUD
document.addEventListener('DOMContentLoaded', () => {
    // FPS counter
    let lastFpsTime = performance.now();
    requestAnimationFrame(updateFPS);
    
    // Sim time
    updateSimTime(0);
    
    // Play/Pause button
    const playPauseBtn = document.getElementById('play-pause');
    if (playPauseBtn) {
        playPauseBtn.addEventListener('click', () => {
            // Toggle logic handled in main JS
        });
    }
    
    // Reset button
    const resetBtn = document.getElementById('reset');
    if (resetBtn) {
        resetBtn.addEventListener('click', resetSimulation);
    }
    
    // Sliders
    const speedSlider = document.getElementById('speed-slider');
    if (speedSlider) {
        speedSlider.addEventListener('input', (e) => {
            // Speed change handled in main JS
        });
    }
    
    const zoomSlider = document.getElementById('zoom-slider');
    if (zoomSlider) {
        zoomSlider.addEventListener('input', (e) => {
            // Zoom change handled in main JS
        });
    }
});

// Export for module use
window.HUD = {
    updateFPS,
    updateSimTime,
    togglePlayPause,
    resetSimulation
};
