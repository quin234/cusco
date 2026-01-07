/**
 * Landing Page Navigation
 * Handles section show/hide functionality for single-page college landing page
 */

(function() {
    'use strict';

    // Initialize navigation when DOM is ready
    document.addEventListener('DOMContentLoaded', function() {
        initNavigation();
    });

    /**
     * Initialize navigation functionality
     */
    function initNavigation() {
        const navLinks = document.querySelectorAll('.nav-link[data-section]');
        const sections = document.querySelectorAll('.content-section');
        const navItems = document.querySelectorAll('.nav-item[data-section]');

        // Add click handlers to all navigation links
        navLinks.forEach(function(link) {
            link.addEventListener('click', function(e) {
                e.preventDefault();
                
                const targetSectionId = this.getAttribute('data-section');
                
                if (targetSectionId) {
                    // ALWAYS hide department overview section first
                    const departmentOverviewSection = document.getElementById('department-overview-section');
                    if (departmentOverviewSection) {
                        departmentOverviewSection.style.display = 'none';
                        departmentOverviewSection.classList.remove('active');
                        departmentOverviewSection.classList.remove('force-show');
                    }
                    
                    // Hide all sections and their tab contents explicitly
                    sections.forEach(function(section) {
                        section.classList.remove('active');
                        section.style.display = 'none'; // Explicitly hide with inline style
                        
                        // Hide all tab contents within this section
                        const tabContents = section.querySelectorAll('.tab-content');
                        tabContents.forEach(function(tabContent) {
                            tabContent.classList.remove('active');
                            tabContent.style.display = 'none';
                        });
                        
                        // Reset all tab buttons within this section
                        const tabButtons = section.querySelectorAll('.tab-btn');
                        tabButtons.forEach(function(tabBtn) {
                            tabBtn.classList.remove('active');
                        });
                        
                        // Ensure department overview section is always hidden
                        if (section.id === 'department-overview-section') {
                            section.style.display = 'none';
                            section.classList.remove('force-show');
                        }
                    });

                    // Show target section (only if it's not the department overview)
                    if (targetSectionId !== 'department-overview-section') {
                        const targetSection = document.getElementById(targetSectionId);
                        if (targetSection) {
                            targetSection.classList.add('active');
                            targetSection.style.display = 'block'; // Explicitly show with inline style
                            
                            // If this is the exams-section, ensure only the first tab is active by default
                            if (targetSectionId === 'exams-section') {
                                // Reset to enrollments tab by default when entering exams section
                                const enrollmentsTab = targetSection.querySelector('#enrollments-tab');
                                const enrollmentsTabContent = targetSection.querySelector('#enrollments-tab-content');
                                if (enrollmentsTab && enrollmentsTabContent) {
                                    // Hide all tab contents first
                                    targetSection.querySelectorAll('.tab-content').forEach(function(tab) {
                                        tab.classList.remove('active');
                                        tab.style.display = 'none';
                                    });
                                    // Hide all tab buttons
                                    targetSection.querySelectorAll('.tab-btn').forEach(function(btn) {
                                        btn.classList.remove('active');
                                    });
                                    // Show enrollments tab by default
                                    enrollmentsTab.classList.add('active');
                                    enrollmentsTabContent.classList.add('active');
                                    enrollmentsTabContent.style.display = 'block';
                                }
                            }
                        }
                    }

                    // Update active state in sidebar
                    navItems.forEach(function(item) {
                        item.classList.remove('active');
                    });
                    
                    const activeNavItem = document.querySelector(`.nav-item[data-section="${targetSectionId}"]`);
                    if (activeNavItem) {
                        activeNavItem.classList.add('active');
                    }

                    // Close mobile sidebar if open
                    const sidebar = document.getElementById('sidebar');
                    if (sidebar && sidebar.classList.contains('open')) {
                        sidebar.classList.remove('open');
                    }

                    // Scroll to top of main content
                    const mainContent = document.getElementById('main-content');
                    if (mainContent) {
                        mainContent.scrollTop = 0;
                    }

                    // Load section-specific data
                    if (targetSectionId === 'academic-config-section') {
                        setTimeout(() => {
                            // Load the active tab's content
                            const activeTab = document.querySelector('#academic-config-section .tab-btn.active');
                            if (activeTab) {
                                if (activeTab.id === 'academic-settings-top-tab' && typeof loadAcademicSettings === 'function') {
                                    loadAcademicSettings();
                                } else if (activeTab.id === 'grading-system-top-tab' && typeof loadGradingSystem === 'function') {
                                    loadGradingSystem();
                                } else if (activeTab.id === 'nominal-roll-top-tab' && typeof loadNominalRollSettings === 'function') {
                                    loadNominalRollSettings();
                                } else if (activeTab.id === 'transcript-template-top-tab' && typeof loadTranscriptTemplate === 'function') {
                                    loadTranscriptTemplate();
                                }
                            } else {
                                // Default to academic settings
                                if (typeof loadAcademicSettings === 'function') {
                                    loadAcademicSettings();
                                }
                            }
                        }, 100);
                    } else if (targetSectionId === 'units-section') {
                        // Load semester 1 units by default when units section is opened
                        setTimeout(() => {
                            if (window.LandingData && typeof window.LandingData.initializeUnitsSection === 'function') {
                                window.LandingData.initializeUnitsSection();
                            } else if (typeof initializeUnitsSection === 'function') {
                                initializeUnitsSection();
                            }
                        }, 100);
                    }
                }
            });
        });

        // Set default active section (dashboard)
        const defaultSection = document.getElementById('dashboard-section');
        if (defaultSection) {
            defaultSection.classList.add('active');
        }

        // Ensure dashboard nav item is active by default
        const defaultNavItem = document.querySelector('.nav-item[data-section="dashboard-section"]');
        if (defaultNavItem) {
            defaultNavItem.classList.add('active');
        }
    }

    // Handle browser back/forward buttons
    window.addEventListener('popstate', function(e) {
        // If needed, can restore section state from history
        // For now, just ensure dashboard is shown
        const sections = document.querySelectorAll('.content-section');
        sections.forEach(function(section) {
            section.classList.remove('active');
        });
        
        const dashboardSection = document.getElementById('dashboard-section');
        if (dashboardSection) {
            dashboardSection.classList.add('active');
        }

        // Update nav active state
        const navItems = document.querySelectorAll('.nav-item[data-section]');
        navItems.forEach(function(item) {
            item.classList.remove('active');
        });
        
        const defaultNavItem = document.querySelector('.nav-item[data-section="dashboard-section"]');
        if (defaultNavItem) {
            defaultNavItem.classList.add('active');
        }
    });

})();

