//********************************************************//
//     pwrseq_vec_dim.c                                   //
//                                                        //
//     Supermicro Computer Confidential                   //
//                                                        //
//     Copyright (c) 2026 by Supermicro Computer          //
//     All rights reserved                                //
//                                                        //
//********************************************************//
#ifndef PWRSEQ_VEC_DIM_C
#define PWRSEQ_VEC_DIM_C

//********************************************************//
// Include File                                           //
//********************************************************//
#include "_user.h"

//********************************************************//
// Parameter Define                                       //
//********************************************************//
#define NR 2
#define NC 2

//********************************************************//
// Global Veriables Declare                               //
//********************************************************//
typedef struct
{
    pwrcell_t bus[4];
    pwrcell_t out[4];
    struct
    {
        UINT8 t_1us:1;
    }time_isr;
    struct
    {
        UINT8 t_1us:1;
    }time;
}_pwrseq_vec_dim_var;

_pwrseq_vec_dim_var pwrseq_vec_dim_var = {
    .bus[0] = { .hi = {.cycle = 8}, .lo = {.cycle = 4}, .force = {.polar = 0} },
    .bus[1] = { .hi = {.cycle = 8}, .lo = {.cycle = 4}, .force = {.polar = 0} },
    .bus[2] = { .hi = {.cycle = 8}, .lo = {.cycle = 4}, .force = {.polar = 0} },
    .bus[3] = { .hi = {.cycle = 8}, .lo = {.cycle = 4}, .force = {.polar = 0} },
    .out[0] = { .hi = {.cycle = 8}, .lo = {.cycle = 4}, .force = {.polar = 0} },
    .out[1] = { .hi = {.cycle = 8}, .lo = {.cycle = 4}, .force = {.polar = 0} },
    .out[2] = { .hi = {.cycle = 8}, .lo = {.cycle = 4}, .force = {.polar = 0} },
    .out[3] = { .hi = {.cycle = 8}, .lo = {.cycle = 4}, .force = {.polar = 0} }
};

//********************************************************//
// pwrseq_vec_dim_Init()                                  //
//                                                        //
// Description: Variable Initialization                   //
//                                                        //
// Input:     None                                        //
//                                                        //
// Return:    None                                        //
//********************************************************//
void pwrseq_vec_dim_Init(void)
{
    pwrcell_Init(&pwrseq_vec_dim_var.bus[0]);
    pwrcell_Init(&pwrseq_vec_dim_var.bus[1]);
    pwrcell_Init(&pwrseq_vec_dim_var.bus[2]);
    pwrcell_Init(&pwrseq_vec_dim_var.bus[3]);
    pwrcell_Init(&pwrseq_vec_dim_var.out[0]);
    pwrcell_Init(&pwrseq_vec_dim_var.out[1]);
    pwrcell_Init(&pwrseq_vec_dim_var.out[2]);
    pwrcell_Init(&pwrseq_vec_dim_var.out[3]);

    pwrseq_vec_dim_var.time_isr.t_1us = 0;
    pwrseq_vec_dim_var.time.t_1us     = 0;
}

void pwrseq_vec_dim_timer_1us_ISR(void)
{
    pwrseq_vec_dim_var.time_isr.t_1us = 1;
}

//********************************************************//
// GPIO Reference Table                                   //
//********************************************************//
typedef struct { GPIO_T* port; UINT32 pin; } pwrseq_gpio_ref_t;
static const pwrseq_gpio_ref_t bus_gpio[4] = { { BUS_0_PORT, BUS_0_BIT }, { BUS_1_PORT, BUS_1_BIT }, { BUS_2_PORT, BUS_2_BIT }, { BUS_3_PORT, BUS_3_BIT } };
static const pwrseq_gpio_ref_t out_gpio[4] = { { OUT_0_PORT, OUT_0_BIT }, { OUT_1_PORT, OUT_1_BIT }, { OUT_2_PORT, OUT_2_BIT }, { OUT_3_PORT, OUT_3_BIT } };

//********************************************************//
// Take Reduction Helpers                                 //
//********************************************************//
static UINT8 pwrseq_or_bus_level(UINT8 start, UINT8 n)
{
    UINT8 k;

    for (k = 0; k < n; k++)
    {
        if (oemgpio_DI_Get(bus_gpio[start + k].port, bus_gpio[start + k].pin)) return 1;
    }
    return 0;
}

void pwrseq_vec_dim_mainLoop(void)
{
UINT32 IRQ = m_oemsys_getIrq();

    if (pwrseq_vec_dim_var.time_isr.t_1us)
    {
        m_oemsys_IrqDis();
        pwrseq_vec_dim_var.time_isr.t_1us = 0;
        m_oemsys_setIrq(IRQ);
        pwrseq_vec_dim_var.time.t_1us = 1;
    }

    // Power cell handlers begin ////////////////////////////////////////////////////
    for (UINT8 i = 0; i < 4; i++)
    {
        if ((i / 2) == 0)
        {
            pwrseq_vec_dim_var.bus[i].hi.condition    = (1);
            pwrseq_vec_dim_var.bus[i].lo.condition    = 0;
            pwrseq_vec_dim_var.bus[i].force.condition = 0;
        }
        else
        {
            pwrseq_vec_dim_var.bus[i].hi.condition    = (0);
            pwrseq_vec_dim_var.bus[i].lo.condition    = 0;
            pwrseq_vec_dim_var.bus[i].force.condition = 0;
        }
    }

    for (UINT8 i = 0; i < 4; i++)
    {
        if ((i / 2) == 0)
        {
            pwrseq_vec_dim_var.out[i].hi.condition    = (1);
            pwrseq_vec_dim_var.out[i].lo.condition    = 0;
            pwrseq_vec_dim_var.out[i].force.condition = 0;
        }
        else
        {
            pwrseq_vec_dim_var.out[i].hi.condition    = (pwrseq_or_bus_level(0*2, 2));
            pwrseq_vec_dim_var.out[i].lo.condition    = 0;
            pwrseq_vec_dim_var.out[i].force.condition = 0;
        }
    }

    for (UINT8 i = 0; i < 4; i++)
        pwrcell_handle(&pwrseq_vec_dim_var.bus[i], pwrseq_vec_dim_var.time.t_1us, pwrseq_vec_dim_var.time.t_1us, bus_gpio[i].port, bus_gpio[i].pin);
    for (UINT8 i = 0; i < 4; i++)
        pwrcell_handle(&pwrseq_vec_dim_var.out[i], pwrseq_vec_dim_var.time.t_1us, pwrseq_vec_dim_var.time.t_1us, out_gpio[i].port, out_gpio[i].pin);
    // Power cell handlers end //////////////////////////////////////////////////////

    pwrseq_vec_dim_var.time.t_1us = 0;
}
#endif  //PWRSEQ_VEC_DIM_C
